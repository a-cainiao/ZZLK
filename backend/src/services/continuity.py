"""Turn one saved shot into scoped identity cards without rendering or changing the source."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from services.shot_design import MAX_SHOTS, chosen_elements, element_catalog
from services.asset_matching import candidates
from services.studio_assets import AssetDraft, Reference, shots_for, update_cards


class Subject(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    element_id: str = Field(min_length=1, max_length=80)
    description: str = Field(max_length=1600)
    variations: str = Field(default="", max_length=400)


class CrossShotReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    source_scene: int = Field(ge=1, le=MAX_SHOTS)
    frame: Literal["first", "last"]
    subjects: list[Subject] = Field(min_length=1, max_length=80)
    scene_indexes: list[int] = Field(min_length=1, max_length=MAX_SHOTS)


def assign_reference(state: dict, request: CrossShotReference, root: Path) -> list[int]:
    """Validate against this revision. All cards are committed together by the caller."""
    source = request.source_scene
    targets = set(request.scene_indexes)
    valid = state["valid"]
    if source not in valid.get("generate_ref_images", []):
        raise ValueError("请选择已保存且有效的参考帧")
    if source in targets or not targets.issubset(valid.get("storyboard", [])):
        raise ValueError("目标必须是来源镜以外的有效分镜")
    outputs = state["outputs"]
    frames = next(r for r in outputs["generate_ref_images"] if r["scene_index"] == source)
    uri = frames.get(request.frame + "_frame_url") or ""
    if not uri.startswith("studio-reference://"):
        raise ValueError("请选择本项目实际生成或导入的图片")
    view = f"第 {source} 镜" + ("首帧" if request.frame == "first" else "尾帧")
    reference = Reference(key=uri.removeprefix("studio-reference://"), view=view)
    catalog = element_catalog(outputs.get("key_elements", []))
    by_id = {e["id"]: e for e in catalog}
    elements = {s["scene_index"]: chosen_elements(s, catalog) for s in outputs["storyboard"]
                if s["scene_index"] in targets | {source}}
    count = state["settings"]["scene_count"]
    affected = set()
    for subject in request.subjects:
        key = subject.element_id
        if key not in elements.get(source, []):
            raise ValueError("请选择来源镜已关联的要素")
        item = by_id[key]
        scope = {i for i in targets if key in elements[i]}
        if not scope:
            raise ValueError(f"所选目标镜头没有关联「{item['name']}」")
        if any(card["locked"] and (card.get("match_mode") == "auto" or scope.intersection(shots_for(card, count)))
               for card in candidates(item, state["assets"])):
            raise ValueError(f"目标镜头已有锁定的「{item['name']}」，请在素材库调整或取消相应镜头")
        card = AssetDraft(kind=item["kind"], name=item["name"], aliases=item["aliases"], description=subject.description,
                          variations=subject.variations, locked=True, references=[reference],
                          scene_indexes=sorted(scope))
        affected.update(update_cards(state, card, root))
    if affected != targets:
        raise ValueError("部分目标镜头没有关联选中的要素，请重新选择")
    return sorted(affected)
