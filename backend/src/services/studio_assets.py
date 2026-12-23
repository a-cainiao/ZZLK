"""Project-scoped image references and versioned visual identity cards."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


IMAGE_KEY = r"[a-f0-9]{64}\.(png|jpg|webp)"
_IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
MAX_IMAGE_SIZE = 12 * 1024 * 1024
MAX_BOUND_REFERENCES = 13  # Reserve one more image slot for the shot's first frame.
CardID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Alias = Annotated[str, Field(min_length=1, max_length=70)]


def identity_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def names_of(card: dict) -> set[str]:
    return {identity_key(name) for name in [card["name"], *card.get("aliases", [])]}


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern="^" + IMAGE_KEY + "$")
    view: str = Field(max_length=40, default="基准图")


class AssetDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    kind: Literal["role", "scene", "object", "style"]
    name: str = Field(min_length=1, max_length=70)
    description: str = Field(default="", max_length=1600)
    variations: str = Field(default="", max_length=400)
    look: str = Field(default="", max_length=200)
    aliases: list[Alias] = Field(default_factory=list, max_length=12)
    # Cards saved before per-element matching explicitly applied to all or fixed shots.
    match_mode: Literal["auto", "fixed"] = "fixed"
    references: list[Reference] = Field(default_factory=list, max_length=6)
    scene_indexes: list[int] = Field(default_factory=list, max_length=60)
    locked: bool = False

    @model_validator(mode="after")
    def validate_references(self):
        if len({r.key for r in self.references}) != len(self.references):
            raise ValueError("同一张基准图只需添加一次")
        if self.kind != "role" and self.look:
            raise ValueError("只有角色可以指定造型")
        if self.match_mode == "auto" and (self.scene_indexes or self.kind == "style"):
            raise ValueError("按要素自动匹配时不指定镜号。风格请使用全部或指定镜头。")
        if len({identity_key(n) for n in [self.name, *self.aliases]}) != 1 + len(self.aliases):
            raise ValueError("名称和别名请勿重复")
        self.scene_indexes = sorted(set(self.scene_indexes))
        return self


class AssetCard(AssetDraft):
    version: int = Field(ge=1)
    character_id: str = ""
    look_id: str = ""


class Binding(BaseModel):
    id: str = Field(max_length=80)
    name: str = Field(max_length=200)
    version: int = Field(ge=1)
    look_id: str = Field(default="", max_length=80)
    character_id: str = Field(default="", max_length=80)
    kind: str = Field(default="", max_length=25)
    description: str = Field(default="", max_length=1600)
    variations: str = Field(default="", max_length=400)
    look: str = Field(default="", max_length=200)
    references: list[Reference] = Field(default_factory=list, max_length=6)
    element_ids: list[str] = Field(default_factory=list, max_length=100)


class ShotAssets(BaseModel):
    scene_index: int
    assets: list[Binding] = Field(max_length=100)


def reference_path(root: Path, project: str, key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", project) or not re.fullmatch(IMAGE_KEY, key):
        raise ValueError("无效的项目素材编号")
    return root / "references" / project / key


def read_reference(root: Path, project: str, key: str) -> bytes:
    """Read exactly the bytes addressed by the immutable studio image key."""
    path = reference_path(root, project, key)
    try:
        if path.resolve() != root.resolve() / "references" / project / key or not path.is_file():
            raise ValueError("项目参考图已缺失，请重新导入")
        with path.open("rb") as source:
            data = source.read(MAX_IMAGE_SIZE + 1)
    except (OSError, RuntimeError) as exc:
        raise ValueError("项目参考图不可读，请重新导入") from exc
    if not data or len(data) > MAX_IMAGE_SIZE or hashlib.sha256(data).hexdigest() != path.stem:
        raise ValueError("项目参考图校验值不符，请重新导入原图")
    return data


def save_image(root: Path, project: str, data: bytes) -> dict:
    if not data or len(data) > MAX_IMAGE_SIZE:
        raise ValueError("基准图不能为空或超过 12 MiB")
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and b"IEND" in data[-16:]:
        ext = "png"
    elif data.startswith(b"\xff\xd8\xff") and data.rstrip().endswith(b"\xff\xd9"):
        ext = "jpg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP" and data[12:16] in {b"VP8 ", b"VP8L", b"VP8X"}:
        ext = "webp"
    else:
        raise ValueError("请选择 PNG、JPEG 或 WebP 图片")
    key = hashlib.sha256(data).hexdigest() + "." + ext
    path = reference_path(root, project, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.resolve() != root.resolve() / "references" / project / key:
        raise ValueError("无效的项目素材路径")
    # An explicit upload of the original bytes can repair a damaged local copy.
    if not path.exists() or path.stat().st_size != len(data) or path.read_bytes() != data:
        partial = path.parent / f"{uuid4().hex}.tmp"
        try:
            partial.write_bytes(data)
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
    return {"key": key, "size": len(data), "type": _IMAGE_TYPES[ext]}


def shots_for(card: dict | None, count: int) -> set[int]:
    """Forced assignments only. Automatic cards require the shot's actual elements."""
    if not card or not card["locked"] or card.get("match_mode") == "auto":
        return set()
    return set(card["scene_indexes"] or range(1, count + 1))


def binding(card: dict) -> dict:
    return Binding.model_validate(card).model_dump()


def visual_traits(asset: dict) -> str:
    stable = " · ".join(filter(None, [asset.get("description"), asset.get("look")]))
    changes = asset.get("variations")
    if changes:
        return f"{stable.rstrip('。') or '沿用基准图中的身份和数量'}。允许按分镜变化的特征为{changes}"
    return stable


def update_cards(state: dict, draft: AssetDraft, root: Path, *, remove=False) -> list[int]:
    cards = state.setdefault("assets", [])
    old = next((c for c in cards if c["id"] == draft.id), None)
    count = state["settings"]["scene_count"]
    if (draft.id or remove) and not old:
        raise ValueError("项目中找不到要修改的素材")
    if old and old["kind"] != draft.kind:
        raise ValueError("已建立的素材不能改变类型")
    affected = shots_for(old, count)
    if remove:
        cards.remove(old)
        return sorted(affected)
    if not old and len(cards) >= 80:
        raise ValueError("一个项目最多添加 80 张素材卡")
    if any(i < 1 or i > count for i in draft.scene_indexes):
        raise ValueError("素材卡的适用镜头超出当前分镜范围")
    for ref in draft.references:
        if not reference_path(root, state["id"], ref.key).is_file():
            raise ValueError("基准图不存在或不属于该项目")
    data = draft.model_dump()
    data["id"] = draft.id or uuid4().hex
    data["version"] = 1 if not old else old["version"] + 1
    if draft.kind == "role":
        same_role = next((c for c in cards if c["kind"] == "role" and
                          identity_key(c["name"]) == identity_key(draft.name)), None)
        data["character_id"] = (old or same_role or {}).get("character_id") or "char_" + uuid4().hex
        data["look_id"] = old["look_id"] if old and old["look"] == draft.look else "look_" + uuid4().hex
    card = AssetCard.model_validate(data).model_dump()
    current = shots_for(card, count)
    for i in current:
        others = [c for c in cards if c["id"] != card["id"] and i in shots_for(c, count)]
        if card["kind"] == "role" and any(c["character_id"] == card["character_id"] for c in others):
            raise ValueError(f"第 {i} 镜已有同一角色的造型，请先调整适用镜头")
        keys = {ref["key"] for c in [card, *others] for ref in c["references"]}
        if len(keys) > MAX_BOUND_REFERENCES:
            raise ValueError(f"第 {i} 镜基准图超过 {MAX_BOUND_REFERENCES} 张，请减少或拆分适用镜头")
    if old:
        cards[cards.index(old)] = card
    else:
        cards.append(card)
    return sorted(current | affected)


def selected_cards(cards: list[dict], ids: list[str], *, locked=True) -> list[dict]:
    """Resolve project-local IDs in the order shown in the execution preview."""
    by_id = {c["id"]: c for c in cards}
    if not ids or len(ids) != len(set(ids)) or any(i not in by_id for i in ids):
        raise ValueError("请选择当前项目中存在且不重复的素材")
    selected = [by_id[i] for i in ids]
    if locked and any(not c["locked"] for c in selected):
        raise ValueError("请先在素材库确认并锁定选中的素材")
    roles = [c["character_id"] for c in selected if c["kind"] == "role"]
    if len(roles) != len(set(roles)):
        raise ValueError("同一角色请选择一个造型")
    return selected


def copy_cards(state: dict, source: dict, ids: list[str], root: Path):
    """Copy an explicit selection. A project never reads another project's images at render time."""
    if state["id"] == source["id"]:
        raise ValueError("请选择其他项目")
    cards = selected_cards(source["assets"], ids)
    if len(state["assets"]) + len(cards) > 80:
        raise ValueError("一个项目最多添加 80 张素材卡")
    for card in cards:
        data = {k: card[k] for k in ("kind", "name", "description", "aliases", "variations", "look", "references")
                if k in card}
        draft = AssetDraft(**data, locked=card["kind"] != "style",
                           match_mode="fixed" if card["kind"] == "style" else "auto")
        for ref in draft.references:
            path = reference_path(root, source["id"], ref.key)
            if not path.is_file() or save_image(root, state["id"], path.read_bytes())["key"] != ref.key:
                raise ValueError("来源项目的基准图已丢失或内容不完整")
        update_cards(state, draft, root)
