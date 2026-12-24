"""Playwright-only Studio process. Allow local HTTP, never a provider connection."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def offline(event, args):
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1"}:
            raise PermissionError("工作台浏览器测试禁止外部连接")
    elif event == "socket.getaddrinfo" and args[0] not in {None, "127.0.0.1", "::1", "localhost"}:
        raise PermissionError("工作台浏览器测试禁止外部域名解析")


if __name__ == "__main__":
    sys.addaudithook(offline)
    if not os.getenv("STUDIO_LOCAL_SESSION") or os.getenv("STUDIO_MEMORY_ONLY") != "1" or not os.getenv("STUDIO_DB"):
        raise RuntimeError("请通过 Playwright 启动隔离的工作台测试服务")
    # Quote tests exercise both allowed and blocked previews using fixture
    # credentials. Never inherit the operator's local pricing or session settings.
    for scope in ("PROJECT", "SESSION"):
        for unit in ("IMAGES", "VIDEOS", "VIDEO_FEN"):
            os.environ.pop(f"STUDIO_{scope}_MAX_{unit}", None)
    os.environ.pop("STUDIO_SHARED_SIGNING_KEY", None)
    os.environ["CANVAS_COMFY_ENABLED"] = "false"
    if os.getenv("STUDIO_TEST_COMFY") == "1":
        from comfy_fixture import Fixture
        gpu = Fixture()
        os.environ.update(gpu.env())
    import uvicorn

    uvicorn.run("main:app", app_dir=str(Path(__file__).resolve().parents[1] / "src"),
                host="127.0.0.1", port=15601, log_level="warning")
