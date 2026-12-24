"""Start the local workbench without colliding with other development servers."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from uuid import uuid4
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def free_port(preferred: int, exclude: int | None = None) -> int:
    for port in range(preferred, min(65536, preferred + 100)):
        if port == exclude:
            continue
        with socket.socket() as probe:
            try:
                probe.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"无法在 {preferred} 附近找到空闲端口")


def start() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="启动本地导演工作台，默认禁用外部模型和存储。")
    parser.add_argument("--configured", action="store_true", help="读取 .env 的模型和存储配置，可能产生费用")
    parser.add_argument("--comfy", action="store_true", help="仅启用服务器本机 ComfyUI，其他模型和存储仍使用默认模拟配置")
    parser.add_argument("--check", action="store_true", help="验证前后端连接后退出")
    parser.add_argument("--stop", action="store_true", help="按前端端口关闭由本脚本启动的工作台")
    parser.add_argument("--api-port", type=int, default=5000)
    parser.add_argument("--port", type=int, default=5173)
    args = parser.parse_args()
    if args.comfy and args.configured:
        parser.error("--comfy 和 --configured 请选择一种模式")
    if min(args.api_port, args.port) < 1 or max(args.api_port, args.port) > 65535:
        parser.error("端口应在 1 至 65535 之间")
    runtime = ROOT / "runtime"
    if args.stop:
        handle = runtime / f"studio-{args.port}.running"
        if handle.is_file():
            handle.unlink()
            print("已通知本地工作台退出")
            return 0
        parser.error("未找到对应的启动记录，请用 --port 指定实际前端端口")
    api_port = free_port(args.api_port)
    port = free_port(args.port, exclude=api_port)
    handle = runtime / f"studio-{port}.running"
    token = uuid4().hex
    api = f"http://{HOST}:{api_port}"
    url = f"http://{HOST}:{port}"
    node = shutil.which("node")
    vite = ROOT / "frontend/node_modules/vite/bin/vite.js"
    if not node or not vite.is_file():
        parser.error("需要 Node.js 和前端依赖，请先运行 npm --prefix frontend ci")
    env = {**os.environ, "PYTHONUTF8": "1", "STUDIO_API_TARGET": api, "VITE_API_BASE_URL": "/api",
           "STUDIO_LOCAL_SESSION": uuid4().hex, "STUDIO_LOCAL_ORIGIN": url}
    if not args.configured:
        env.update(PYTHON_DOTENV_DISABLED="1", LLM_PROVIDER="mock", MEDIA_PROVIDER="mock",
                   STORAGE_PROVIDER="local", OBJECT_STORAGE_PROVIDER="local", REDIS_ENABLED="false",
                   STUDIO_ENABLE_REAL_MEDIA="false", STUDIO_ENABLE_LLM="false",
                   MEDIA_ALLOW_REAL_VIDEO="false", MEDIA_ALLOW_REAL_IMAGES="false", CANVAS_COMFY_ENABLED="false")
    if args.comfy:
        from dotenv import dotenv_values
        local = dotenv_values(ROOT / ".env", interpolate=False)
        for key in ("CANVAS_COMFY_WORKFLOWS", "CANVAS_COMFY_PORT", "STUDIO_WORKERS_GPU"):
            if key not in env and local.get(key):
                env[key] = local[key]
        env["CANVAS_COMFY_ENABLED"] = "true"
    commands = [
        (ROOT, [sys.executable, "-m", "uvicorn", "main:app", "--app-dir", "backend/src",
                "--host", HOST, "--port", str(api_port)]),
        (ROOT / "frontend", [node, str(vite), "--host", HOST, "--port", str(port), "--strictPort"]),
    ]
    processes: list[subprocess.Popen] = []
    runtime.mkdir(exist_ok=True)
    handle.write_text(token, encoding="ascii")
    try:
        for cwd, command in commands:
            processes.append(subprocess.Popen(command, cwd=cwd, env=env))
        deadline = time.monotonic() + 60
        for endpoint in (api + "/studio", url + "/api/studio"):
            while time.monotonic() < deadline:
                if any(p.poll() is not None for p in processes):
                    raise RuntimeError("工作台进程已退出，请检查上方日志")
                try:
                    with urlopen(endpoint, timeout=2) as response:
                        catalog = json.load(response)
                    if catalog.get("steps"):
                        break
                except (URLError, TimeoutError, ValueError):
                    pass
                time.sleep(.25)
            else:
                raise RuntimeError("工作台启动超时，未能连接 " + endpoint)
        print(f"\n自由画布 {url}/canvas   导演工作台 {url}/studio   后端 {api}", flush=True)
        print("已使用环境配置" if args.configured else
              "已启用本机 ComfyUI，云模型与云存储已禁用" if args.comfy else "外部模型和云存储已禁用", flush=True)
        if args.check:
            return 0
        print(f"按 Ctrl+C 退出，或运行 python scripts/studio_dev.py --stop --port {port}", flush=True)
        while all(p.poll() is None for p in processes):
            if not handle.is_file() or handle.read_text(encoding="ascii") != token:
                return 0
            time.sleep(.5)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        if handle.is_file() and handle.read_text(encoding="ascii") == token:
            handle.unlink(missing_ok=True)
        for p in processes:
            if p.poll() is None:
                p.terminate()
        for p in processes:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    raise SystemExit(start())
