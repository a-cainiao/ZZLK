"""Reusable material selections and reversible edits from the asset canvas."""
from __future__ import annotations

import hashlib
import re
from contextlib import ExitStack
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agents.shot_scope import normalize, scene_indexes
from services.asset_matching import references_for
from services.local_edit import inspect_clip
from services.project_media import clip_digest, import_clip, matches_ratio, media_available, media_path
from services.seedance import VideoChoice
from services.shot_design import MAX_SHOTS
from services.studio_assets import CardID, reference_path, selected_cards
from services.studio_edit import replacement_cuts
from services.studio_runtime import fingerprint


class ClipSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    revision: int = Field(ge=0)
    clip_id: CardID
    scene_index: int = Field(ge=1, le=MAX_SHOTS)
    offset: float = Field(default=0, ge=0, le=1800)


class SavedSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=48)
    card_ids: list[CardID] = Field(min_length=1, max_length=16)
    action: str = Field(min_length=1, max_length=1600)
    output: Literal["script", "clip"]
    duration: int = Field(default=5, ge=4, le=15)
    video_choice: VideoChoice | None = None


def clip_id(clip):
    # Older library clips predate job IDs. Their project-local filename is immutable.
    return clip.get("clip_id") or fingerprint(clip["video_url"])[:32]


def available_clip(root, project, uri):
    if not uri.startswith("studio-clip://"):
        return False
    return media_available(root, project, uri.removeprefix("studio-clip://"))


def intact_clip(root, project, clip):
    """A readable path may hold different bytes than the selected take."""
    uri = clip.get("video_url", "")
    if not uri.startswith("studio-clip://"):
        return False
    digest = clip.get("sha256") or (clip.get("review") or {}).get("sha256")
    return media_available(root, project, uri.removeprefix("studio-clip://"), clip.get("file_bytes"), digest)


def used_sources(root, state):
    """A direct import and a library upload of the same file have different URLs."""
    sources = set()
    for row in state["outputs"].get("video_generation", []):
        if row["scene_index"] in state["valid"].get("video_generation", []):
            sources.add(row["video_url"])
            if digest := clip_digest(root, state["id"], row):
                sources.add(digest)
    return sources


def import_candidates(store, state, uploads, card_ids):
    """Commit all files in one revision. Never alter the current takes or a waiting task."""
    cards = selected_cards(state["assets"], card_ids) if card_ids else []
    items = [dict(id=c["id"], name=c["name"], version=c["version"], category=c["kind"], images=[])
             for c in cards]
    root, project, ratio = store.path.parent, state["id"], state["settings"]["ratio"]
    existing = state.get("asset_clips", [])
    known = {c["sha256"] for c in existing if c.get("sha256") and intact_clip(root, project, c)}
    rows = []
    with ExitStack() as cleanup:
        for upload in uploads:
            name = Path(upload.filename.replace("\\", "/")).name[:140]
            try:
                clip = import_clip(root, project, upload.file, upload.filename, None, 0, required_ratio=ratio)
            except ValueError as exc:
                raise ValueError(f"「{name}」{exc}。本批未导入") from exc
            path = media_path(root, project, clip["video_url"].removeprefix("studio-clip://"))
            cleanup.callback(path.unlink, missing_ok=True)
            if clip["sha256"] in known:
                raise ValueError(f"「{name}」与已有候选或本批其他文件重复。本批未导入，可多次引用同一段原片")
            known.add(clip["sha256"])
            rows.append(dict(clip, clip_id=uuid4().hex, ratio=ratio, mute=not clip["has_audio"],
                             card_ids=card_ids, items=items, action=name, model="", references=[], prompt=""))
        saved = store.save({**state, "asset_clips": [*existing, *rows]}, f"导入 {len(rows)} 段本地候选短片")
        cleanup.pop_all()
    return saved


def clip_matches(root, state, *, limit=3):
    """Rank by actual project-local references. This is not a visual review."""
    if not state.get("asset_clips") or not state["valid"].get("storyboard"):
        return {}
    valid, out = state["valid"], state["outputs"]
    current = {r["scene_index"]: r["video_url"] for r in out.get("video_generation", [])
               if r["scene_index"] in valid.get("video_generation", [])}
    bound = {r["scene_index"]: {a["id"]: a.get("version") for a in r["assets"]}
             for r in out.get("asset_binding", []) if r["scene_index"] in valid.get("asset_binding", [])}
    candidates = [c for c in reversed(state["asset_clips"]) if c["ratio"] == state["settings"]["ratio"]
                  and intact_clip(root, state["id"], c)]
    matches = {}
    for shot in out.get("storyboard", []):
        i = shot["scene_index"]
        if i not in valid["storyboard"] or i in state.get("locks", {}).get("video_generation", []):
            continue
        ranked = []
        for clip in candidates:
            if clip["duration"] + .04 < shot["duration"] or clip["video_url"] == current.get(i):
                continue
            same = [a["name"] for a in clip["items"] if a["id"] in bound.get(i, {})
                    and a.get("version") == bound[i][a["id"]]]
            reason = "同版素材 · " + "、".join(same[:3]) if same else "画幅与标称时长符合"
            ranked.append(dict(clip_id=clip_id(clip), reason=reason, count=len(same)))
        if ranked:
            matches[i] = sorted(ranked, key=lambda x: -x["count"])[:limit]
    return matches


def requested_offset(text: str) -> float:
    """One explicit source in-point per recommendation. Never guess on malformed timecodes."""
    markers = list(re.finditer(r"(?:从|入点(?:为|是|设为|[：:])?)第?(\d{1,4}(?:\.\d{1,3})?)秒(?:开始|起)?", text))
    if not markers and not re.search(r"入点|秒", text):
        return 0
    if len(markers) != 1:
        raise ValueError("请指定一个统一入点，例如“每段从第 0.5 秒开始”。不同入点请逐镜标明镜号")
    match = markers[0]
    offset = float(match[1])
    if offset > 1800 or re.search(r"入点|秒", text[:match.start()] + text[match.end():]):
        raise ValueError("请只指定一个 0 至 1800 秒的入点，不要同时指定截取长度")
    return offset


def propose_clip(message, state, root):
    text = normalize(message)
    text = re.sub(r"(?:不要|禁止|不用|无需|不|别)(?:再|重新)?(?:生成视频|生成图片|出图|补拍|重拍)", "", text)
    suggest = re.search(r"推荐|挑选|找一?段|选一?段|匹配", text)
    if (not re.search("刚才|最新|最近|候选|素材短片|试拍", text)
            or not (suggest or re.search("采用|用到|放到|换到|放在|替换|换成|用于|放入", text))
            or re.search("不要|不用|取消|不采用|不换|如何|怎么|别|禁止", text)):
        return None
    indexes = scene_indexes(text)
    if len(indexes) != 1 or not state.get("asset_clips"):
        raise ValueError("请先准备候选短片并指定一个目标镜头")
    offset = requested_offset(text)
    i = indexes[0]
    if suggest and not re.search("刚才|最新|最近", text):
        # The three suggestions shown on the canvas may all be too short for
        # this in-point. Only return a suggestion that passes the actual probe.
        matches = clip_matches(root, state, limit=None).get(i, [])
        taken = used_sources(root, state)
        probes = {}
        for match in matches:
            choice = ClipSelection(revision=state["revision"], scene_index=i, clip_id=match["clip_id"], offset=offset)
            try:
                row, adoption = prepare_adoption(root, state, choice, probes=probes)
                if row["video_url"] not in taken and row["sha256"] not in taken:
                    return adoption
            except (ValueError, OSError):
                continue
        raise ValueError(f"第 {i} 镜没有可推荐的候选短片，请核对分镜、锁定、画幅和入点。未启动生成")
    choice = ClipSelection(revision=state["revision"], clip_id=clip_id(state["asset_clips"][-1]),
                           scene_index=i, offset=offset)
    return prepare_adoption(root, state, choice)[1]


def probe_candidate(root: Path, state, identifier: str, probes):
    """Share file reads within a preview, never between preview and confirmation."""
    clip = next((c for c in state.get("asset_clips", []) if clip_id(c) == identifier), None)
    if not clip or not clip["video_url"].startswith("studio-clip://"):
        raise ValueError("找不到本项目的候选短片")
    path = media_path(root, state["id"], clip["video_url"].removeprefix("studio-clip://"))
    if not path.is_file() or path.is_symlink():
        raise ValueError("候选短片文件已缺失或不可用")
    if path not in probes:
        try:
            probes[path] = {"info": inspect_clip(path)}
        except (RuntimeError, ValueError, OSError) as exc:
            probes[path] = {"error": "无法读取候选文件" if isinstance(exc, OSError) else str(exc)}
    probe = probes[path]
    if "error" in probe:
        raise ValueError(probe["error"])
    info = probe["info"]
    ratio = state["settings"]["ratio"]
    if clip["ratio"] != ratio or not matches_ratio(info.width, info.height, ratio):
        raise ValueError(f"短片画幅与项目 {ratio} 不符，请选择相同画幅的短片")
    if "digest" not in probe:
        try:
            with path.open("rb") as source:
                probe["digest"] = hashlib.file_digest(source, "sha256").hexdigest()
        except OSError as exc:
            raise ValueError("读取候选短片失败，请检查文件是否可用") from exc
    if clip.get("sha256", probe["digest"]) != probe["digest"]:
        raise ValueError("本地候选短片内容已变化，请重新导入或选择其他版本")
    return dict(video_url=clip["video_url"], source_duration=info.duration, size=f"{info.width}×{info.height}",
                has_audio=info.has_audio, source="local", asset_clip_id=identifier, sha256=probe["digest"],
                description=clip["action"], task_id=clip.get("task_id"),
                asset_versions=[{key: a[key] for key in ("name", "id", "version")} for a in clip["items"]])


def prepare_adoption(root: Path, state, choice: ClipSelection, *, probes=None, batch=False):
    i, offset = choice.scene_index, choice.offset
    if i not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成目标分镜")
    if i in state.get("locks", {}).get("video_generation", []):
        raise ValueError(f"第 {i} 镜视频已锁定，请先解锁")
    source = probe_candidate(root, state, choice.clip_id, probes if probes is not None else {})
    shot = state["outputs"]["storyboard"][i-1]
    end = round(offset + shot["duration"], 6)
    if end > source['source_duration'] + .04:
        raise ValueError(f"短片 {source['source_duration']:.2f} 秒，从 {offset:g} 秒无法截取 {shot['duration']} 秒，不会自动补拍")
    prior = next((r for r in state["outputs"].get("video_generation", []) if r["scene_index"] == i), {})
    row = dict(**source, scene_index=i, duration=shot["duration"], clip_in=offset)
    affected = {k: [i] if k == "quality_check" else [0]
                for k in ("quality_check", "timeline", "video_integration", "asset_management")
                if (i if k == "quality_check" else 0) in state["valid"].get(k, [])}
    view = dict(**choice.model_dump(), previous=prior.get("version_number"), previous_url=prior.get("video_url"),
                source=row["description"], video_url=row["video_url"], end=end, size=row["size"],
                source_duration=row["source_duration"], materials=row["asset_versions"], invalidated=affected,
                images=0, videos=0, receipt=fingerprint([state["id"], choice.model_dump(), row]))
    view.update(replacement_cuts(state, prior, row))
    if not batch and view.get("edit_changes"):
        view["sync_receipt"] = fingerprint(["sync_edit", view["receipt"], state["edit_decision"]["id"],
                                            view["edit_changes"]])
    return row, view


def save_selection(root: Path, state, request: SavedSelection):
    cards = selected_cards(state["assets"], request.card_ids)
    snapshot = []
    for card in cards:
        refs = references_for(card, request.action) if request.output == "clip" else []
        for ref in refs:
            if not reference_path(root, state["id"], ref["key"]).is_file():
                raise ValueError(f"「{card['name']}」的基准图已缺失")
        snapshot.append(dict(id=card["id"], name=card["name"], version=card["version"], references=refs))
    record = dict(id=uuid4().hex, **request.model_dump(), cards=snapshot)
    state.setdefault("selections", []).append(record)


def resolve_selection(root: Path, state, identifier: str):
    record = next((r for r in state.get("selections", []) if r["id"] == identifier), None)
    if not record:
        raise LookupError("没有此选材方案")
    cards = {card["id"]: card for card in state.get("assets", [])}
    notes, errors = [], []
    for saved in record["cards"]:
        card = cards.get(saved["id"])
        if not card or not card["locked"]:
            errors.append(f"「{saved['name']}」已删除或未锁定")
            continue
        if card["version"] != saved["version"]:
            notes.append(f"「{saved['name']}」由 v{saved['version']} 变为 v{card['version']}，载入后使用当前版本")
        if record["output"] == "clip":
            actual = references_for(card, record["action"])
            if saved["references"] != actual:
                notes.append(f"「{saved['name']}」的参考图或视角顺序已变化")
            if any(not reference_path(root, state["id"], r["key"]).is_file() for r in actual):
                errors.append(f"「{saved['name']}」有图片文件缺失")
    return dict(**record, notes=notes, errors=errors, current_revision=state["revision"])
