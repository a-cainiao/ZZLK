"""Compile exactly one media card, then invoke the existing project media adapter."""
from __future__ import annotations

from pathlib import Path
from shutil import which
from typing import Callable, NamedTuple

from services import canvas_render, comfy_templates, comfyui, seedream
from services import canvas_transforms as transforms
from services.canvas_orders import Order, Request
from services.canvas_store import Asset, Document, now
from services.canvas_tools import tool_for
from services.media import get_media_service
from services.media_policy import media_session
from services.seedance import validate_spec
from services.studio_assets import read_reference, save_image
from services.studio_generation import image_model, media_capabilities
from services.studio_models import rack
from services.video_cost import budget_issue, quote


def compile_card(state: dict, request: Request, doc: Document, assets: dict[str, Asset], root: Path):
    nodes = {n.id: n for n in doc.nodes}
    node = nodes.get(request.node_id)
    if not node:
        raise ValueError("请选择要生成的图片或视频卡片")
    tool = tool_for(node.tool, node.tool_version)
    if tool.executor not in EXECUTORS:
        raise ValueError("请选择要生成的图片或视频卡片")
    if issue := tool.unavailable():
        raise ValueError(issue)
    args = dict(**request.model_dump(), project_revision=state["revision"], name=node.title, kind=node.kind,
                ratio=node.ratio, mode=node.mode, tool=tool.id, tool_version=tool.version, params=node.params)
    incoming = [(nodes[e.source], assets.get(e.asset_id)) for e in doc.edges if e.target == node.id]
    return EXECUTORS[tool.executor].prepare(args, state, request, node, incoming, root)


def _prepare_media(args, state, request, node, incoming, root):
    texts, refs, ids = [], [], []
    total = 0
    preset = node.params.get("preset")
    if preset and request.real:
        raise ValueError("本机工作流不能提交为云模型任务")
    for src, asset in incoming:
        if src.kind == "text":
            if not src.prompt.strip():
                raise ValueError(f"请先填写上游文本「{src.title}」")
            texts.append(src.prompt.strip())
            continue
        if not asset or asset.kind != "image":
            raise ValueError(f"请先在「{src.title}」上传或生成图片，并选择输入版本")
        if request.real or preset:
            if asset.origin == "mock":
                raise ValueError(f"「{src.title}」是模拟占位，请切换到真实图片")
            total += len(read_reference(root, state["id"], asset.key))
            if total > 45 * 1024 * 1024:
                raise ValueError("输入图片合计超过 45 MiB，请减少参考图")
        refs.append(asset.key)
        ids.append(asset.id)
    prompt = "\n\n".join(filter(None, [*texts, node.prompt.strip()]))
    if not prompt:
        raise ValueError("请输入提示词或连接一张文本卡片")
    if len(prompt) > 10000:
        raise ValueError("合并后的提示词超过 10000 字，请缩短上游文本")
    if preset:
        template, target = comfy_templates.resolve(preset)
        if node.kind != target.kind:
            raise ValueError("本机模板输出与节点类型不一致")
        if len(refs) != int(target.needs_image):
            raise ValueError("请先连接一张有原件的图片" if target.needs_image else "此模板只接受文字，请移除参考图")
        if node.kind == "video" and not which("ffprobe"):
            raise ValueError("本机视频需要 FFprobe 验证原件")
        w, h = template.dimensions(node.ratio)
        args["mode"] = "first_frame_only"
        local = Order(**args, prompt=prompt, inputs=ids, references=refs, target=target,
                      resolution=f"{w}×{h}", model=f"ComfyUI · {target.name} v{target.version} · {target.digest[:8]}")
        comfyui.preflight(template)
        return local, []
    issues, options = [], {}
    if request.real and not media_capabilities()[node.kind + "s"]:
        issues.append("当前未开启真实生成，请先在模型设置中配置密钥和生成上限，或使用模拟模式")
    if node.kind == "video":
        count = {"first_frame_only": 1, "first_last_frame": 2}.get(node.mode)
        if count and len(ids) != count:
            raise ValueError("首帧模式需要连接 1 张图片" if count == 1 else "首尾帧模式需要按顺序连接 2 张图片")
        if node.mode == "reference_image" and not ids:
            raise ValueError("请先连接至少 1 张参考图")
        defaults = rack.video_defaults()
        model, resolution = defaults.resolve(node.video_choice)
        validate_spec(model, resolution, node.duration)
        if (node.mode == "reference_image" and request.real
                and not model.lower().startswith(("doubao-seedance-2-0-", "doubao-seedance-2-5-"))):
            issues.append("当前视频模型未启用多图参考，请改用首帧或首尾帧")
        estimate = quote(model, resolution, node.ratio, node.duration)
        if request.real and (problem := budget_issue(estimate["estimated_fen"], defaults.budget_fen)):
            issues.append(problem)
        options.update(estimate=estimate, budget_fen=defaults.budget_fen, duration=node.duration,
                       resolution=resolution)
    else:
        model = image_model()
        seedream.check_references(model, len(refs), needs_tail=False)
        if request.real and len(set(refs)) != len(refs):
            raise ValueError("请移除重复的参考图片")
    if node.kind != "video":
        args["mode"] = "first_frame_only"
    order = Order(**args, prompt=prompt, inputs=ids, references=refs, model=model, **options)
    return order, issues


def result_asset(order: Order, uri: str, metadata: dict) -> Asset:
    image = order.kind == "image"
    key = ""
    if order.real:
        prefix = "studio-reference://" if image else "studio-clip://"
        if not uri.startswith(prefix):
            raise ValueError("生成服务未返回可保存的项目素材")
        key = uri.removeprefix(prefix)
    return Asset(id=order.request_id, node_id=order.node_id, name=order.name, kind=order.kind,
                 tool=order.tool, tool_version=order.tool_version, params=order.params,
                 origin="generated" if order.real else "mock", created=now(), key=key, ratio=order.ratio,
                 prompt=order.prompt, inputs=order.inputs, model=order.model, mode=order.mode,
                 duration=order.duration, resolution=order.resolution, size=metadata.get("actual_size") or "",
                 sha256=metadata.get("sha256", ""))


def _generate_media(root: Path, project: str, order: Order, frames=None) -> Asset:
    """The document cannot select a provider URL, credentials, or spending policy."""
    video = order.kind == "video"
    refs = ["studio-reference://" + k for k in order.references if k]
    with media_session(mock=not order.real, frame_mode=order.mode, studio=(root, project, order.ratio),
                       video_spec=(order.model, order.resolution) if video else None,
                       mute=True, approved={order.kind: 1} if order.real else {}):
        service = get_media_service(planned_videos=int(video), planned_images=int(not video))
        if not video:
            result = service.generate_reference_image_artifact(
                scene_index=0, prompt=order.prompt, image_type="canvas", reference_urls=refs)
            return result_asset(order, result.url, {"actual_size": result.size})
        multi = order.mode == "reference_image"
        result = service.generate_video(
            scene_index=0, description=order.prompt, duration=order.duration, reference_urls=refs if multi else [],
            first_frame_url=refs[0] if refs and not multi else None,
            last_frame_url=refs[1] if order.mode == "first_last_frame" and len(refs) == 2 else None)
        return result_asset(order, result["video_url"], result.get("video_usage", {}))


def _prepare_title(args, state, request, node, incoming, root):
    if request.real:
        raise ValueError("代码片头仅使用本地渲染")
    title = incoming[0][0].prompt if incoming else node.prompt
    title = " ".join(title.split())
    if not title or len(title) > 32:
        raise ValueError("请填写 1 至 32 字的标题，已连接文本时使用上游内容")
    w, h = canvas_render.SIZES[node.ratio]
    return Order(**args, model="Canvas 2D + FFmpeg", prompt=title, inputs=[], references=[],
                 resolution=f"{w}×{h}", duration=canvas_render.SECONDS, fps=canvas_render.FPS), []


def _render_title(root, project, order, frames):
    clip = canvas_render.encode(root, project, order.ratio, frames)
    return Asset(id=order.request_id, node_id=order.node_id, name=order.name, kind="video", tool=order.tool,
                 tool_version=order.tool_version, params=order.params, origin="local", created=now(),
                 key=clip["video_url"].removeprefix("studio-clip://"), size=clip["size"], ratio=order.ratio,
                 duration=clip["source_duration"], model=order.model, prompt=order.prompt, sha256=clip["sha256"])


def _prepare_stage(args, state, request, node, incoming, root):
    if request.real:
        raise ValueError("3D Box 只使用浏览器本地渲染")
    p = node.params
    label = (f"{p['setup']} · {p['light']} · {p['focal']:g} mm · 距离 {p['distance']:g} m"
             f" · 环绕 {p['azimuth']:g}° · 俯仰 {p['pitch']:g}°")
    w, h = canvas_render.SIZES[node.ratio]
    return Order(**args, model="3D Box · WebGL", prompt=label, inputs=[], references=[], resolution=f"{w}×{h}"), []


def _render_stage(root, project, order, frames):
    image = save_image(root, project, frames[0])
    return Asset(id=order.request_id, node_id=order.node_id, name=order.name, kind="image",
                 tool=order.tool, tool_version=order.tool_version, params=order.params, origin="local",
                 created=now(), key=image["key"], size=order.resolution, ratio=order.ratio,
                 model=order.model, prompt=order.prompt)


class Executor(NamedTuple):
    prepare: Callable
    generate: Callable


# Only server-owned implementations are executable. Nothing in a project or its
# archive can supply a provider URL, a path, code or an executable command.
EXECUTORS = {
    "media": Executor(_prepare_media, _generate_media),
    "ffmpeg.image": Executor(transforms.prepare_image, transforms.image),
    "ffmpeg.video": Executor(transforms.prepare_video, transforms.video),
    "motion.title": Executor(_prepare_title, _render_title),
    "stage.camera": Executor(_prepare_stage, _render_stage),
}


def generate(root: Path, project: str, order: Order, frames: list[bytes] | None = None, *,
             record: Callable[[str], None] | None = None, receipt: str = "") -> Asset:
    tool = tool_for(order.tool, order.tool_version)
    if order.target:
        if not record:
            raise ValueError("本机任务需要持久化回执")
        return comfyui.execute(root, project, order, record, receipt)
    return EXECUTORS[tool.executor].generate(root, project, order, frames)
