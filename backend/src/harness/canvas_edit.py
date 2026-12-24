"""Translate selected originals into existing Studio edits, only on explicit confirmation."""
from __future__ import annotations

from pydantic import Field, model_validator

from agents import assembly
from harness.clip_edits import apply_adoption, apply_assembly
from services.canvas_store import CanvasModel, Document, Ratio
from services.project_media import media_available
from services.shot_design import MAX_SHOTS
from services.studio_assets import CardID
from services.studio_choices import ClipSelection, clip_id, prepare_adoption
from services.studio_generation import sign_preview, verify_signature
from services.studio_runtime import Conflict, fingerprint


class Edit(CanvasModel):
    revision: int = Field(ge=0)
    project_revision: int = Field(ge=0)
    ratio: Ratio
    cut_id: CardID | None = None
    scene_index: int | None = Field(default=None, ge=1, le=MAX_SHOTS)

    @model_validator(mode="after")
    def target(self):
        if bool(self.cut_id) != bool(self.scene_index):
            raise ValueError("替换时请选择草稿片段和正式镜头")
        return self


class EditOrder(Edit):
    digest: str


def summary(state):
    shots = state["outputs"].get("storyboard", [])
    data = {r["scene_index"]: r for r in state["outputs"].get("video_generation", [])}
    editable = not (state["outputs"] or state.get("asset_clips") or state.get("video_versions")
                    or state.get("edit_decision") or state.get("run") or state.get("director_task")
                    or any(state.get("locks", {}).values()))
    return dict(project_revision=state["revision"], ratio=state["settings"]["ratio"], flexible_ratio=editable,
                shots=[dict(index=s["scene_index"], title=s.get("title", ""), duration=s["duration"],
                            locked=s["scene_index"] in state.get("locks", {}).get("video_generation", []),
                            version=data.get(s["scene_index"], {}).get("version_number")) for s in shots])


def _candidate(root, state, asset):
    """Stage a library record in memory. Both preview and apply re-probe the real file."""
    if asset.kind != "video" or not asset.key or not asset.duration:
        raise ValueError("只能采用有原件的视频版本")
    if not media_available(root, state["id"], asset.key, sha256=asset.sha256):
        raise ValueError(f"「{asset.name}」原片缺失或内容发生变化，请重新上传")
    existing = state.setdefault("asset_clips", [])
    uri = "studio-clip://" + asset.key
    for row in existing:
        if row["video_url"] == uri:
            if row.get("sha256", asset.sha256) != asset.sha256:
                raise ValueError("素材库与画布对同一原片的记录不一致，请先核对")
            return clip_id(row)
    identifier = fingerprint(["canvas", uri])[:32]
    if any(clip_id(c) == identifier for c in existing):
        raise ValueError("候选短片编号冲突，请检查项目")
    existing.append(dict(clip_id=identifier, video_url=uri, source_duration=asset.duration, duration=asset.duration,
                         clip_in=0, size=asset.size, ratio=state["settings"]["ratio"], sha256=asset.sha256,
                         action=asset.name[:140], model=asset.model, prompt=asset.prompt, items=[],
                         references=[], card_ids=[], canvas_asset_id=asset.id))
    return identifier


def _describe_files(state, probed):
    """Use file evidence rather than caller-supplied sizes or audio claims."""
    by_id = {row["asset_clip_id"]: row for row in probed}
    for clip in state["asset_clips"]:
        identifier = clip_id(clip)
        if "canvas_asset_id" in clip and identifier in by_id:
            source = by_id[identifier]
            clip.update(size=source["size"], source_duration=source["source_duration"],
                        duration=source["source_duration"], has_audio=source["has_audio"], mute=not source["has_audio"])


def _stage(studio, project, request: Edit):
    state = studio.writable(project, request.project_revision)
    root = studio.store.path.parent
    with studio.runtime.db() as db:
        db.execute("BEGIN")
        snapshot = studio.store.canvas.read(db, project, state["title"])
        if request.revision != snapshot["revision"]:
            raise Conflict("画布已更改，请重新预览剪辑")
        doc = Document.model_validate(snapshot["document"])
        cuts = [c for c in doc.cuts if not request.cut_id or c.id == request.cut_id]
        if not cuts:
            raise ValueError("请先将视频版本加入剪辑")
        assets = {k: studio.store.canvas.asset(db, project, k) for k in {c.asset_id for c in cuts}}

    current = summary(state)
    if request.ratio != current["ratio"]:
        if not current["flexible_ratio"]:
            raise ValueError("已有制作数据，不能从画布改变正式画幅，请在工作台处理")
        state["settings"]["ratio"] = request.ratio
        state["settings"]["design_sources"]["ratio"] = "manual"
    if (state.get("run") or {}).get("auto_delivery"):
        raise ValueError("项目有自动交付授权，请先在工作台核对目标，未改变授权")
    mapping = {key: _candidate(root, state, a) for key, a in assets.items()}
    if request.scene_index is not None:
        cut = cuts[0]
        choice = ClipSelection(revision=state["revision"], clip_id=mapping[cut.asset_id],
                               scene_index=request.scene_index, offset=cut.offset)
        row, proposal = prepare_adoption(root, state, choice)
        if proposal.get("edit_issue"):
            raise ValueError(proposal["edit_issue"])
        related = [r["scene_index"] for r in state["outputs"].get("video_generation", [])
                   if r["scene_index"] != request.scene_index and proposal["previous_url"]
                   and r["video_url"] == proposal["previous_url"]]
        _describe_files(state, [row])
        label = apply_adoption(state, row, proposal, bool(proposal.get("edit_changes")))
        view = dict(mode="replace", proposal=proposal, related=related, label=label)
    else:
        items = [assembly.Segment(clip_id=mapping[c.asset_id], offset=c.offset, duration=c.duration,
                                  title=assets[c.asset_id].name[:140]) for c in cuts]
        draft = assembly.propose(root, state, assembly.Assembly(revision=state["revision"], items=items))
        _describe_files(state, draft["clips"])
        label = apply_assembly(state, draft)
        view = dict(mode="assemble", draft=draft, label=label)
    order = EditOrder(**request.model_dump(), digest=fingerprint(view))
    return state, order, view


def preview(studio, project: str, request: Edit):
    _, order, view = _stage(studio, project, request)
    return dict(**view, confirmation=sign_preview(project, order))


def apply(studio, project: str, request: Edit, token: str):
    state, order, view = _stage(studio, project, request)
    if not token:
        raise ValueError("请先预览并确认本次剪辑范围")
    verify_signature(project, order, token, error="剪辑范围或确认已过期，请重新预览")
    saved = studio.store.save(state, "画布 · " + view["label"], canvas_revision=request.revision)
    return summary(saved)
