"""Compose one library candidate from design guides, independently of shot renders."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from graphs.nodes.common import load_prompt
from services import seedream
from services.asset_matching import references_for
from services.llm import render_prompt
from services.media import get_media_service
from services.media_policy import media_session
from services.shot_design import FIRST
from services.studio_assets import CardID, IMAGE_KEY, read_reference, reference_path
from services.studio_generation import image_model, media_capabilities, sign_preview
from services.studio_models import rack


GUIDE_PARTS = {
    "role": ["整体", "脸型", "服装", "体型", "发型", "配饰", "风格"],
    "scene": ["整体", "空间布局", "建筑外观", "陈设", "材质", "光影", "风格"],
    "object": ["整体", "形状", "材质", "颜色", "数量与比例", "细节", "风格"],
    "style": ["整体", "配色", "光影", "材质", "构图", "风格"],
}


class DesignGuide(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern="^" + IMAGE_KEY + "$")
    parts: list[str] = Field(min_length=1, max_length=6)
    note: str = Field(default="", max_length=200)


def save_guides(state: dict, card_id: str, guides: list[DesignGuide], root: Path):
    """Keep inspiration out of asset versions, bindings, script prompts and cross-project copies."""
    card = next((c for c in state["assets"] if c["id"] == card_id), None)
    if not card:
        raise ValueError("请先选择当前项目的素材卡")
    if len({g.key for g in guides}) != len(guides):
        raise ValueError("同一张生图参考只需添加一次，可以同时勾选多个用途")
    for guide in guides:
        parts = set(guide.parts)
        if (not parts.issubset(GUIDE_PARTS[card["kind"]]) or len(parts) != len(guide.parts)
                or ("整体" in parts and len(parts) > 1)):
            raise ValueError("请选择适用于此类素材的参考用途，整体不能与局部用途同时勾选")
        if not reference_path(root, state["id"], guide.key).is_file():
            raise ValueError("生图参考不存在或不属于当前项目，请重新选择")
    if guides:
        state.setdefault("artwork_guides", {})[card_id] = [g.model_dump() for g in guides]
    else:
        state.get("artwork_guides", {}).pop(card_id, None)


class ArtworkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    card_id: CardID
    view: str = Field(min_length=1, max_length=40, default="基准图")
    identity_source: CardID | Literal["auto", ""] = "auto"
    use_card_references: bool = True


class ArtworkInput(BaseModel):
    key: str
    source: Literal["guide", "identity", "card"]
    label: str
    note: str = ""


class ArtworkOrder(ArtworkRequest):
    """All billable inputs come from the current project snapshot, never from the client."""
    version: int
    name: str
    prompt: str
    ratio: str
    model: str
    inputs: list[ArtworkInput]
    source_label: str

    @property
    def references(self):
        return [item.key for item in self.inputs]


def _artwork_inputs(cards, card, source):
    """Borrow a confirmed identity for a new look without binding the old wardrobe to shots."""
    eligible = {}
    if card["kind"] == "role" and card.get("character_id") and card["look"] and not card["references"]:
        eligible = {c["id"]: c for c in cards if c.get("character_id") == card["character_id"]
                    and c["kind"] == "role" and c["locked"] and c["references"] and c["id"] != card["id"]}
    if source == "auto":
        source = next(iter(eligible)) if len(eligible) == 1 else ""
    if not source:
        return card["references"], ""
    if source not in eligible:
        raise ValueError("请选择同一角色已有基准图的锁定造型。当前卡已有图片时只使用卡内图片。")
    origin = eligible[source]
    label = f"{origin['name']} · {origin['look'] or '默认造型'} · v{origin['version']}"
    return references_for(origin, "面部特写"), label


def prepare_artwork(state: dict, request: ArtworkRequest, root: Path) -> ArtworkOrder:
    card = next((c for c in state["assets"] if c["id"] == request.card_id), None)
    if not card:
        raise ValueError("请先在当前项目中保存素材卡")
    template = load_prompt("asset_reference")
    settings = state["settings"]
    turnaround = "三视图" in request.view
    if turnaround and card["kind"] != "role":
        raise ValueError("角色三视图仅适用于角色卡")
    refs, label = _artwork_inputs(state["assets"], card, request.identity_source)
    guides = state.get("artwork_guides", {}).get(card["id"], [])
    inputs = [ArtworkInput(key=g["key"], source="guide", label="、".join(g["parts"]), note=g["note"])
              for g in guides]
    # Explicit partial uses win even when the same file is also a full reference.
    explicit = {entry.key for entry in inputs}
    if label or request.use_card_references:
        inputs.extend(ArtworkInput(key=r["key"], source="identity" if label else "card",
                                   label=r["view"] or "基准图") for r in refs if r["key"] not in explicit)
    if len(inputs) == len(guides):
        label = ""
    model_id = image_model()
    limit = seedream.reference_limit(model_id, needs_tail=False)
    if len(inputs) > limit:
        raise ValueError(f"当前图片模型最多接收 {limit} 张输入图，已选 {len(inputs)} 张。请减少生图参考或取消沿用原图。")
    for i, entry in enumerate(inputs, 1):
        try:
            read_reference(root, state["id"], entry.key)
        except ValueError as exc:
            raise ValueError(f"输入图片 {i} · {exc}") from exc
    ratio = "16:9" if turnaround else settings["ratio"]
    prompt = render_prompt(template.user, {
        "name": card["name"], "description": card["description"],
        "look": card["look"], "view": request.view, "ratio": ratio, "new_look": bool(label),
        "inputs": inputs, "has_guides": bool(guides), "kind": card["kind"],
        "parts": {part for guide in guides for part in guide["parts"]},
        "style": settings.get("style") or "自然统一", "guidance": template.section("turnaround" if turnaround else card["kind"]),
    })
    model = "火山方舟 · " + model_id
    return ArtworkOrder(**request.model_dump(), version=card["version"], name=card["name"], prompt=prompt,
                        model=model, ratio=ratio, inputs=inputs, source_label=label)


def artwork_preview(state: dict, request: ArtworkRequest, root: Path) -> dict:
    order = prepare_artwork(state, request, root)
    enabled = media_capabilities()["images"] > 0
    return {"prompt": order.prompt, "ratio": order.ratio, "model": order.model if enabled else "", "input_count": len(order.references),
            "references": order.references, "source_label": order.source_label,
            "inputs": [entry.model_dump() for entry in order.inputs],
            "images": 1, "videos": 0, "models_revision": rack.revision,
            "confirmation": sign_preview(state["id"], order) if enabled else ""}


def generate_artwork(root: Path, project: str, order: ArtworkOrder) -> str:
    with media_session(mock=False, frame_mode=FIRST, studio=(root, project, order.ratio), approved={"image": 1}):
        service = get_media_service(planned_images=1)
        result = service.generate_reference_image_artifact(
            scene_index=0, image_type="asset_reference", prompt=order.prompt,
            reference_urls=["studio-reference://" + key for key in order.references],
        )
    if not result.url.startswith("studio-reference://"):
        raise ValueError("未收到可用的项目图片，请先核对供应商记录")
    return result.url.removeprefix("studio-reference://")
