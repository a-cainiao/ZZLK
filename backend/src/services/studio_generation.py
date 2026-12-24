"""Explicit per-plan media opt-in and project-local handling of provider artifacts."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from tempfile import SpooledTemporaryFile
from urllib.parse import urlsplit

from services import seedream
from services.media_policy import MediaBudget, MediaPolicyError
from services.project_media import MAX_CLIP_SIZE, import_clip
from services.shot_design import PAIR
from services.studio_assets import MAX_IMAGE_SIZE, read_reference, save_image
from services.studio_models import rack
from settings import get_settings

_SIGNING_KEY = os.environ.get("STUDIO_SHARED_SIGNING_KEY", "").encode() or secrets.token_bytes(32)
if len(_SIGNING_KEY) < 32:
    raise ValueError("STUDIO_SHARED_SIGNING_KEY 需至少 32 字节")


def media_capabilities():
    if rack.active:
        return rack.active.limits()
    limits = {"images": 0, "videos": 0}
    if os.getenv("STUDIO_ENABLE_REAL_MEDIA", "").lower() not in {"1", "true"}:
        return limits
    settings = get_settings()
    if settings.media.provider != "volcengine" or not settings.video.api_key:
        return limits
    for kind, default in (("image", 2), ("video", 1)):
        try:
            MediaBudget().check(kind, 1)
            limits[kind + "s"] = int(os.getenv("MEDIA_MAX_REAL_" + kind.upper() + "S", str(default)))
        except (ValueError, MediaPolicyError):
            continue
    return limits


def image_model() -> str:
    return rack.active.preferences.image_model if rack.active else get_settings().image.model


def validate_generation(plan, state, scopes, errors, frame_plan, *, root=None):
    """Validate chargeable counts against the final resolved scopes, never client estimates."""
    images = sum(frame_plan[i]["count"] for i in scopes.get("generate_ref_images", []))
    videos = len(scopes.get("video_generation", []))
    image_requests = None
    if plan.real_images or plan.real_video:
        checked = set()

        def check_file(i, uri):
            if not root or not uri or uri in checked:
                return
            checked.add(uri)
            try:
                read_reference(root, state["id"], uri.removeprefix("studio-reference://"))
            except ValueError as exc:
                errors.append(f"第 {i} 镜 · {exc}")

        caps = media_capabilities()
        for enabled, count, kind, label in ((plan.real_images, images, "images", "图片"),
                                            (plan.real_video, videos, "videos", "视频")):
            if not enabled:
                continue
            if not count:
                errors.append(f"本次没有待执行的{label}任务，请取消真实生成")
            if not caps[kind]:
                errors.append(f"工作台未启用真实{label}生成")
            elif count > caps[kind]:
                unit = "张" if kind == "images" else "段"
                advice = ("请减少镜头或在「设置 → 图片与视频」调整上限后重新预览。"
                          if rack.active else "请缩小镜头范围。")
                errors.append(f"计划生成 {count} {unit}{label}，超过本次上限 {caps[kind]} {unit}。{advice}")
        if plan.real_images and caps["images"]:
            model = image_model()
            for i in scopes.get("generate_ref_images", []):
                check_file(i, frame_plan[i].get("reuse_first_url"))
                for entry in frame_plan[i].get("reference_inputs", []):
                    check_file(i, entry["key"])
            if seedream.single_output(model):
                image_requests = images
                for index in scopes.get("generate_ref_images", []):
                    frame = frame_plan[index]
                    try:
                        seedream.check_references(model, frame.get("reference_count", 0),
                                                  needs_tail=frame["mode"] == PAIR)
                    except ValueError as exc:
                        errors.append(f"第 {index} 镜{exc}")
        if plan.real_video:
            frames = {r["scene_index"]: r for r in state["outputs"].get("generate_ref_images", [])}
            missing = []
            for i in scopes.get("video_generation", []):
                if i in scopes.get("generate_ref_images", []):
                    valid = plan.real_images
                else:
                    row = frames.get(i, {})
                    fields = ["first_frame_url"]
                    if frame_plan[i]["mode"] == PAIR:
                        fields.append("last_frame_url")
                    valid = all((row.get(k) or "").startswith("studio-reference://") for k in fields)
                    if valid:
                        for key in fields:
                            check_file(i, row[key])
                if not valid:
                    missing.append(str(i))
            if missing:
                errors.append("第 " + "、".join(missing) + " 镜缺少实际参考帧，请先导入或选择真实生图")
    return images, videos, image_requests


def _signature(project, plan, expires, video=None):
    # Sort stringified keys so round-tripping numbered shot maps through a browser
    # cannot change a signature. Include the server-resolved price and defaults.
    data = {"plan": plan.model_dump(mode="json"), "video": video}
    if getattr(plan, "real_images", False):
        data["image_model"] = image_model()
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    payload = f"{project}|{rack.revision}|{expires}|{type(plan).__name__}|{encoded}".encode()
    return hmac.new(_SIGNING_KEY, payload, hashlib.sha256).hexdigest()


def sign_preview(project, plan, video=None):
    expires = int(time.time()) + 600
    return f"{expires}." + _signature(project, plan, expires, video)


def verify_preview(project, plan, confirmation: str, video=None):
    if not (plan.real_images or plan.real_video):
        return
    verify_signature(project, plan, confirmation, video if plan.real_video else None)


def verify_signature(project, plan, confirmation: str, video=None, *, error="真实媒体任务需要重新预览并确认本次付费范围"):
    expires, _, signature = confirmation.partition(".")
    if (not expires.isascii() or not expires.isdigit() or len(expires) > 12 or int(expires) < time.time()
            or not signature.isascii() or not hmac.compare_digest(signature, _signature(project, plan, expires, video))):
        raise ValueError(error)


def image_input(root: Path, project: str, uri: str) -> str:
    if not uri.startswith("studio-reference://"):
        raise ValueError("真实媒体只能使用当前项目已保存的图片")
    key = uri.removeprefix("studio-reference://")
    data = read_reference(root, project, key)
    mime = {".jpg": "jpeg", ".webp": "webp", ".png": "png"}[Path(key).suffix]
    return f"data:image/{mime};base64," + base64.b64encode(data).decode("ascii")


def _download(url: str, destination, limit: int):
    import requests

    # Called only with fresh provider responses, never with links from a project or chat.
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise ValueError("生成服务未返回可下载的 HTTPS 文件")
    with requests.get(url, stream=True, allow_redirects=False, timeout=(10, 120)) as response:
        if response.status_code != 200:
            raise ValueError("供应商文件下载失败，请核对已提交任务，避免重复计费")
        for block in response.iter_content(1024 * 512):
            if destination.tell() + len(block) > limit:
                raise ValueError("生成结果超出项目的单个文件上限")
            destination.write(block)
        destination.seek(0)


def store_generated_image(root: Path, project: str, url: str, encoded: str) -> str:
    if encoded:
        data = base64.b64decode(encoded, validate=True)
    else:
        with SpooledTemporaryFile(max_size=MAX_IMAGE_SIZE) as stream:
            _download(url, stream, MAX_IMAGE_SIZE)
            data = stream.read()
    return "studio-reference://" + save_image(root, project, data)["key"]


def store_generated_clip(root: Path, project: str, url: str, duration: int) -> dict:
    with SpooledTemporaryFile(max_size=8 * 1024 * 1024) as stream:
        _download(url, stream, MAX_CLIP_SIZE)
        return import_clip(root, project, stream, "generated.mp4", duration, 0)
