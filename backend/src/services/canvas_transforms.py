"""Offline transforms. Every transformation reads one pinned source and appends a version."""
from pathlib import Path
from tempfile import TemporaryDirectory

from services.canvas_orders import Order
from services.canvas_store import Asset, now
from services.local_edit import extract_frame, transform_picture, trim_clip
from services.project_media import import_clip, media_available, media_path
from services.studio_assets import read_reference, reference_path, save_image


def _source(request, incoming, kind):
    if request.real:
        raise ValueError("本工具只支持本地处理")
    if len(incoming) != 1 or not (source := incoming[0][1]) or not source.key or source.kind != kind:
        media = "一张图片" if kind == "image" else "一段视频"
        raise ValueError(f"请连接{media}的原件，不能使用模拟占位")
    return source


def prepare_video(args, state, request, node, incoming, root):
    source = _source(request, incoming, "video")
    if not media_available(root, state["id"], source.key, sha256=source.sha256):
        raise ValueError("原片缺失或已变化")
    if node.kind == "image":
        seconds = node.params["seconds"]
        if source.duration is not None and seconds >= source.duration:
            raise ValueError(f"请选择小于原片时长 {source.duration:g} 秒的时间")
        description = f"截取第 {seconds:g} 秒的画面"
    else:
        start, length = node.params["start"], node.params["length"]
        if source.duration is not None and start + length > source.duration + .001:
            raise ValueError(f"截取范围超出原片时长 {source.duration:g} 秒")
        description = f"截取 {start:g}–{start+length:g} 秒，共 {length:g} 秒。保留已有原声"
    return Order(**args, model="FFmpeg", inputs=[source.id], references=[source.key],
                 digests=[source.sha256], prompt=description), []


def prepare_image(args, state, request, node, incoming, root):
    source = _source(request, incoming, "image")
    read_reference(root, state["id"], source.key)
    return Order(**args, model="FFmpeg", inputs=[source.id], references=[source.key],
                 prompt=" · ".join(node.params.values())), []


def _result(order, **details):
    return Asset(id=order.request_id, node_id=order.node_id, name=order.name, kind=order.kind,
                 origin="local", tool=order.tool, tool_version=order.tool_version, params=order.params,
                 created=now(), model=order.model, prompt=order.prompt, inputs=order.inputs, **details)


def video(root, project, order: Order, frames=None):
    key = order.references[0]
    if not media_available(root, project, key, sha256=order.digests[0]):
        raise ValueError("原片在预览后发生变化，请重新确认")
    path = media_path(root, project, key)
    try:
        if order.kind == "image":
            data = extract_frame(path, order.params["seconds"])
            return _result(order, key=save_image(root, project, data)["key"])
        with TemporaryDirectory() as folder:
            clip = Path(folder) / "segment.mp4"
            trim_clip(path, clip, **order.params)
            with clip.open("rb") as stream:
                stored = import_clip(root, project, stream, clip.name, None, 0)
        return _result(order, key=stored["video_url"].removeprefix("studio-clip://"),
                       sha256=stored["sha256"], duration=stored["source_duration"], size=stored["size"])
    except (OSError, RuntimeError) as exc:
        raise ValueError("本地处理失败，请检查 FFmpeg 和原片解码支持") from exc


def image(root, project, order: Order, frames=None):
    key = order.references[0]
    read_reference(root, project, key)
    try:
        data = transform_picture(reference_path(root, project, key), **order.params)
    except (OSError, RuntimeError) as exc:
        raise ValueError("请检查原图是否完整、像素数是否超限及 FFmpeg 的图片解码支持") from exc
    result = save_image(root, project, data)
    w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return _result(order, key=result["key"], size=f"{w}×{h}")
