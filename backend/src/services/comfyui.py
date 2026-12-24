"""Small loopback-only ComfyUI adapter. Fetching a receipt never queues new work."""
from __future__ import annotations

import json
import re
import time
from fractions import Fraction
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Callable
from uuid import uuid4

import requests

from services.canvas_store import Asset, now
from services.canvas_orders import Order, Target
from services.comfy_templates import MODEL_FIELDS, Template, port, resolve
from services.local_edit import _Clip, _input, _run
from services.project_media import MAX_CLIP_SIZE, import_clip
from services.studio_assets import MAX_IMAGE_SIZE, read_reference, save_image


class LocalClient:
    def __init__(self):
        self.origin = f"http://127.0.0.1:{port()}"
        self.session = requests.Session()
        self.session.trust_env = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.session.close()

    def _read(self, method, path, sink, maximum, **kwargs):
        try:
            with self.session.request(method, self.origin + path, stream=True, allow_redirects=False,
                                      timeout=(3, 25), **kwargs) as response:
                if response.status_code != 200:
                    if path == "/prompt" and response.status_code == 400:
                        raise ValueError("ComfyUI 拒绝模板，请检查模型文件、节点参数与服务版本")
                    raise ValueError(f"本机 ComfyUI 返回 HTTP {response.status_code}，请检查服务与模板")
                size = 0
                for piece in response.iter_content(64 * 1024):
                    size += len(piece)
                    if size > maximum:
                        raise ValueError("ComfyUI 返回内容超过项目上限")
                    sink.write(piece)
        except requests.RequestException as exc:
            if path == "/prompt":
                raise ValueError("提交状态不明，请先核对本机 ComfyUI 队列。未自动重发") from exc
            raise ValueError("无法访问项目服务器上的 ComfyUI，请检查服务与端口。未切换云端") from exc

    def data(self, path, **kwargs):
        with SpooledTemporaryFile(max_size=1 << 20) as stream:
            self._read("POST" if kwargs else "GET", path, stream, 4 << 20, **kwargs)
            stream.seek(0)
            try:
                reply = json.load(stream)
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise ValueError("ComfyUI 返回格式异常") from exc
        if not isinstance(reply, dict):
            raise ValueError("ComfyUI 返回格式异常")
        return reply

    def check(self, template: Template):
        # Look up only the classes actually used. A full node catalog can be very large.
        classes = {}
        for block in template.graph.values():
            kind = block.class_type
            if kind not in classes:
                info = self.data("/object_info/" + kind).get(kind)
                if not isinstance(info, dict) or not isinstance(info.get("input"), dict):
                    raise ValueError("ComfyUI 缺少节点 " + kind)
                classes[kind] = info["input"].get("required", {})
            for field in MODEL_FIELDS.intersection(block.inputs):
                model = block.inputs[field]
                options = classes[kind].get(field, []) if isinstance(classes[kind], dict) else []
                choices = options[0] if isinstance(options, list) and options else None
                if choices == "COMBO" and len(options) > 1 and isinstance(options[1], dict):
                    choices = options[1].get("options")
                if not isinstance(choices, list) or model not in choices:
                    raise ValueError(f"ComfyUI 未列出模型 {model}，请检查安装与模板设置")

    def upload(self, key: str, data: bytes) -> str:
        name = "yz-" + uuid4().hex + Path(key).suffix
        reply = self.data("/upload/image", files={"image": (name, data)}, data={"type": "input"})
        if reply.get("name") != name or reply.get("subfolder") or reply.get("type") != "input":
            raise ValueError("ComfyUI 未确认本次参考图")
        return name

    def submit(self, graph: dict) -> str:
        reply = self.data("/prompt", json={"prompt": graph})
        code = reply.get("prompt_id")
        if not isinstance(code, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", code):
            raise ValueError("未收到有效 ComfyUI 回执，请先核对本机队列。未自动重发")
        return code

    def wait(self, code: str, target: Target, prefix: str, timeout=1800) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = self.data("/history/" + code).get(code)
            if row is None:
                time.sleep(1)
                continue
            if not isinstance(row, dict):
                raise ValueError("本机任务记录无效")
            status = row.get("status") or {}
            if not isinstance(status, dict) or status.get("status_str") in {"error", "failed"}:
                raise ValueError("本机模型运行失败，请在 ComfyUI 核对显存与模型依赖")
            outputs = row.get("outputs")
            result = outputs.get(target.output) if isinstance(outputs, dict) else None
            if not isinstance(result, dict):
                raise ValueError("本机模型未返回模板指定的输出")
            files = result.get("images") or result.get("videos")
            if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
                raise ValueError("本机模板必须返回一个文件")
            item = files[0]
            name = item.get("filename")
            ext = "png" if target.kind == "image" else "mp4"
            if (not isinstance(name, str) or not re.fullmatch(re.escape(prefix) + r"[_0-9-]{1,45}\." + ext, name)
                    or item.get("type") != "output" or item.get("subfolder")):
                raise ValueError("本机输出文件与本次作业不匹配")
            return name
        raise ValueError("本机任务仍未返回，可稍后从画布任务取回。未重复提交")

    def download(self, name, stream, maximum):
        self._read("GET", "/view", stream, maximum, params={"filename": name, "type": "output"})
        stream.seek(0)


def preflight(template: Template):
    with LocalClient() as client:
        client.check(template)


def _validate_video(path: Path, info: _Clip, target: Target, resolution: str) -> None:
    if info.has_audio or f"{info.width}×{info.height}" != resolution:
        raise ValueError("本机模板需返回尺寸匹配的静音视频")
    frames, fps = target.frames, target.fps
    # Allow sub-frame MP4 timebase rounding, including fractional frame rates.
    if not frames or not fps or abs(info.duration * fps - frames) > .1:
        raise ValueError("本机视频时长与确认的模板不一致")
    # Count decodable frames rather than trusting an MP4 header's declared count.
    raw = _run(["ffprobe", "-v", "error", "-select_streams", str(info.video_index),
                "-count_frames", "-show_entries", "stream=nb_read_frames,avg_frame_rate",
                "-of", "json", *_input(path)], timeout=45)
    try:
        stream, = json.loads(raw)["streams"]
        count = int(stream["nb_read_frames"])
        rate = float(Fraction(stream["avg_frame_rate"]))
    except (ValueError, KeyError, TypeError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("无法核对本机视频的有效帧数与帧率") from exc
    if count != frames or abs(rate - fps) > .001:
        raise ValueError(f"本机模板需返回 {frames} 帧、{fps:g} fps 的视频")


def execute(root: Path, project: str, order: Order, record: Callable[[str], None], code: str = "") -> Asset:
    """Only an original dispatch may enter the upload and /prompt branch."""
    template, target = resolve(order.target.id)
    if order.real or order.target != target:
        raise ValueError("ComfyUI 模板或执行机配置已变化，请核对原任务")
    prefix = "yingzuo_" + order.request_id
    with LocalClient() as client, SpooledTemporaryFile(max_size=8 << 20) as media:
        if not code:
            image = ""
            if target.needs_image:
                key = order.references[0]
                image = client.upload(key, read_reference(root, project, key))
            graph = template.expand(prompt=order.prompt, seed=order.params["seed"],
                                    ratio=order.ratio, image=image, prefix=prefix)
            code = client.submit(graph)
            record(code)
        name = client.wait(code, target, prefix)
        video = target.kind == "video"
        client.download(name, media, MAX_CLIP_SIZE if video else MAX_IMAGE_SIZE)
        info = dict(id=order.request_id, node_id=order.node_id, name=order.name, kind=order.kind, tool=order.tool,
                    tool_version=order.tool_version, params=order.params, origin="local", created=now(),
                    model=order.model, prompt=order.prompt, inputs=order.inputs, ratio=order.ratio)
        if video:
            try:
                clip = import_clip(root, project, media, name, None, 0, required_ratio=order.ratio,
                                   validate=lambda p, i: _validate_video(p, i, target, order.resolution))
            except RuntimeError as exc:
                raise ValueError("请检查本地 FFprobe 和视频解码支持") from exc
            return Asset(**info, key=clip["video_url"].removeprefix("studio-clip://"), size=clip["size"],
                         duration=clip["source_duration"], sha256=clip["sha256"])
        data = media.read()
        if (not data.startswith(b"\x89PNG\r\n\x1a\n") or
                (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")) != template.dimensions(order.ratio)):
            raise ValueError("本机模板未返回尺寸匹配的 PNG 图片")
        return Asset(**info, key=save_image(root, project, data)["key"], size=order.resolution)
