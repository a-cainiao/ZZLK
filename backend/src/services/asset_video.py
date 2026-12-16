"""Standalone library reference clips. No first-frame synthesis or storyboard mutations."""
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from graphs.nodes.common import load_prompt
from services.asset_matching import references_for
from services.llm import render_prompt
from services.media import get_media_service
from services.media_policy import media_session
from services.seedance import VideoChoice, validate_spec
from services.video_cost import budget_issue, effective_budget, quote
from services.studio_assets import CardID, reference_path, selected_cards, visual_traits
from services.studio_generation import media_capabilities, sign_preview
from services.studio_models import rack
from settings import get_settings


class ClipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    card_ids: list[CardID] = Field(min_length=1, max_length=16)
    action: str = Field(min_length=1, max_length=1600)
    duration: int = Field(ge=4, le=15, strict=True)
    video_choice: VideoChoice | None = None
    video_budget_fen: int | None = Field(default=None, ge=1, le=100_000_000, strict=True)


class ClipOrder(ClipRequest):
    model: str
    resolution: str
    estimate: dict
    budget_fen: int | None
    ratio: str
    mute: bool
    prompt: str
    items: list[dict]
    references: list[str]


def prepare_clip(state: dict, request: ClipRequest, root: Path) -> tuple[ClipOrder, list[str]]:
    cards = selected_cards(state["assets"], request.card_ids)
    settings = state["settings"]
    defaults = rack.video_defaults()
    budget = effective_budget(defaults, request.video_budget_fen)
    project_choice = VideoChoice.model_validate(settings["video_config"]) if settings.get("video_config") else None
    model, resolution = defaults.resolve(request.video_choice or project_choice)
    estimate = quote(model, resolution, settings["ratio"], request.duration)
    errors = []
    try:
        validate_spec(model, resolution, request.duration)
    except ValueError as exc:
        errors.append(str(exc))
    if issue := budget_issue(estimate["estimated_fen"], budget):
        errors.append(issue)
    numbers, items = {}, []
    total = 0
    categories = {"role": "角色", "scene": "场景", "object": "道具", "style": "风格"}
    for card in cards:
        views = []
        for ref in references_for(card, request.action):
            key = ref["key"]
            if key not in numbers:
                path = reference_path(root, state["id"], key)
                if not path.is_file():
                    errors.append(f"「{card['name']}」的基准图文件已缺失")
                else:
                    total += path.stat().st_size
                numbers[key] = len(numbers) + 1
            views.append(f"图片{numbers[key]}（{ref['view'] or '基准图'}）")
        items.append(dict(id=card["id"], name=card["name"], aliases=card.get("aliases", []), version=card["version"],
                          category=categories[card["kind"]], images=views, traits=visual_traits(card)))
    if not numbers:
        errors.append("直接生成视频至少需要一张已采用的基准图，请先在素材库添加图片。")
    if len(numbers) > 9 or total > 45 * 1024 * 1024:
        errors.append("素材画布单次最多使用 9 张不同基准图，合计 45 MiB，请减少连接或压缩图片。")
    if not media_capabilities()["videos"]:
        errors.append("真实视频已关闭。当前只能预览，未提交任务。")
    elif not model.lower().startswith(("doubao-seedance-2-0-", "doubao-seedance-2-5-")):
        errors.append("此入口需要支持多图参考的 Seedance 2.0 或 2.5 模型 ID。可改用制作流程的首帧方式。")
    mute = settings.get("audio_mode") != "source" or not get_settings().video.generate_audio
    prompt = render_prompt(load_prompt("asset_video").user, {
        "items": items, "action": request.action, "duration": request.duration, "ratio": settings["ratio"],
        "style": settings.get("style"), "requirements": settings.get("requirements"), "mute": mute,
    })
    return ClipOrder(**request.model_dump(), model=model, resolution=resolution, estimate=estimate,
                     budget_fen=budget, prompt=prompt, items=items,
                     references=list(numbers), ratio=settings["ratio"], mute=mute), errors


def clip_preview(state, request, root):
    order, errors = prepare_clip(state, request, root)
    return {**order.model_dump(), "images": 0, "videos": 1, "errors": errors, "models_revision": rack.revision,
            "confirmation": sign_preview(state["id"], order) if not errors else ""}


def generate_clip(root: Path, project: str, order: ClipOrder) -> dict:
    with media_session(mock=False, frame_mode="reference_image", studio=(root, project, order.ratio),
                       mute=order.mute, video_spec=(order.model, order.resolution), approved={"video": 1}):
        result = get_media_service(planned_videos=1).generate_video(
            scene_index=0, description=order.prompt, duration=order.duration,
            reference_urls=["studio-reference://" + key for key in order.references],
        )
    if not result["video_url"].startswith("studio-clip://"):
        raise ValueError("未收到可用的项目视频，请先核对供应商记录")
    return dict(video_url=result["video_url"], task_id=result.get("task_id"), **result.get("video_usage", {}))
