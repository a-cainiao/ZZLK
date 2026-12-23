"""Version-pinned editorial decisions, independent from the written storyboard."""
from __future__ import annotations

from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from services.studio_assets import CardID


class Cut(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    scene_index: int = Field(ge=1, le=60)
    version_id: CardID
    clip_in: float = Field(ge=0, le=1800)
    duration: float = Field(ge=.2, le=1800)
    transition: Literal["cut", "fade"] = "cut"
    muted: bool = False


class Mix(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    source: int = Field(ge=0, le=200)
    narration: int = Field(ge=0, le=200)
    music: int = Field(ge=0, le=200)
    duck: bool = True


class EditDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    cuts: list[Cut] = Field(max_length=60)
    mix: Mix | None = None
    instruction: str = Field(default="", max_length=4000)


def film_shots(state):
    """A saved cut can reuse a shot or deliberately leave it out of delivery."""
    edit = state.get("edit_decision")
    if edit:
        return sorted({cut["scene_index"] for cut in edit["cuts"]})
    return list(range(1, state["settings"]["scene_count"] + 1))


def stale_references(state):
    """Identify saved cuts that still refer to a different take of a valid shot."""
    adopted = {r["scene_index"]: r.get("version_id") for r in state["outputs"].get("video_generation", [])
               if r["scene_index"] in state["valid"].get("video_generation", [])}
    return sorted({cut["scene_index"] for cut in (state.get("edit_decision") or {}).get("cuts", [])
                   if cut["scene_index"] in adopted and cut["version_id"] != adopted[cut["scene_index"]]})


def verify_versions(state):
    decision = state.get("edit_decision")
    if not decision:
        return
    clips = {r["scene_index"]: r for r in state["outputs"].get("video_generation", [])
             if r["scene_index"] in state["valid"].get("video_generation", [])}
    for cut in decision["cuts"]:
        _validate_cut(clips.get(cut["scene_index"]), cut)


def validate_mix(settings, mix):
    if not mix:
        return
    mode = settings["audio_mode"]
    if mode in {"music", "silent"}:
        raise ValueError("静音或仅配乐模式下请使用默认混音")
    if mix["narration"] and mode != "narration":
        raise ValueError("混入旁白需要先开启项目旁白")
    if mix["music"] and not settings.get("music_key"):
        raise ValueError("请先导入混音所需的背景音乐")
    if not any(mix[k] for k in ("source", "music", "narration")):
        raise ValueError("请至少保留一条音轨，或切换到静音模式")


def _validate_cut(row, cut):
    i = cut["scene_index"]
    if not row or row.get("version_id") != cut["version_id"]:
        raise ValueError(f"第 {i} 镜采用版本已变更，请重新确认剪辑决定")
    available = row.get("source_duration") or row["duration"]
    if cut["clip_in"] + cut["duration"] > available + .04:
        raise ValueError(f"第 {i} 镜裁切区间超出原片 {available:g} 秒")


def validate_edit(state, request):
    if not request.cuts:
        if request.mix:
            raise ValueError("混音前请先选择剪辑片段")
        return
    record = request.model_dump()
    validate_mix(state["settings"], record["mix"])
    rows = {r["scene_index"]: r for r in state["outputs"].get("video_generation", [])
            if r["scene_index"] in state["valid"].get("video_generation", [])}
    if sum(c.duration for c in request.cuts) > 1800:
        raise ValueError("剪辑后总时长不能超过 30 分钟")
    for cut in record["cuts"]:
        _validate_cut(rows.get(cut["scene_index"]), cut)


def inspection_ranges(row, cuts):
    """Source timecodes for a shot, independent of placement on the final timeline."""
    spans = {(cut["clip_in"], cut["duration"]) for cut in cuts if cut["scene_index"] == row["scene_index"]
             and cut["version_id"] == row.get("version_id")}
    if not spans:
        spans.add((row.get("clip_in", 0), row["duration"]))
    return [[start, round(start + duration, 6)] for start, duration in sorted(spans)]


def review_covers(row, cuts):
    """Keep approval for trims and repeated use, never for unseen source frames."""
    review = row.get("review") or {}
    if review.get("verdict") != "approved" or review.get("version_id", row.get("version_id")) != row.get("version_id"):
        return False
    # Old decisions only checked the storyboard interval. A move or a shorter
    # trim is safe, but adding a new interval must reopen the human checkpoint.
    covered = []
    for start, end in sorted(review.get("ranges", inspection_ranges(row, []))):
        if covered and start <= covered[-1][1]:
            covered[-1][1] = max(covered[-1][1], end)
        else:
            covered.append([start, end])
    return all(any(left <= start and end <= right for left, right in covered)
               for start, end in inspection_ranges(row, cuts))


def inspection_issue(clip, report, cuts, *, offline=False):
    """A tool report cannot extend a human approval or attest to a different file."""
    if report.get("version_id") != clip.get("version_id"):
        return "审片依据与当前版本不一致"
    status = report.get("file_status")
    local = clip["video_url"].startswith("studio-clip://")
    if clip["video_url"].startswith("mock://") and status != "simulated":
        return "模拟片段只能记录为模拟检查"
    if local and not offline:
        if report.get("ranges") != inspection_ranges(clip, cuts):
            return "文件检查未覆盖当前剪辑区间"
        # Failed checks are useful evidence for replacement or manual reinspection.
        if status == "failed" and report.get("visual_check") == "文件变化，需重新审片":
            return ""
        if status not in {"passed", "failed"}:
            return "原片缺少有效的文件检查"
        digest = report.get("sha256")
        hashes = (clip.get("sha256"), (clip.get("review") or {}).get("sha256"))
        if status == "passed" and (not digest or any(v and v != digest for v in hashes)):
            return "文件检查与当前原片的校验值不一致"
    review = (clip.get("review") or {}).get("verdict")
    approved = review_covers(clip, cuts)
    expected = "人工通过" if approved else "人工退回" if review == "rejected" else "未检查画面"
    if report.get("visual_check", "未检查画面") != expected:
        return "质检结论与当前剪辑区间的人工意见不一致"
    return ""


def stale_inspections(state):
    """Identify only real shots whose file checks no longer cover the selected ranges."""
    out, valid = state["outputs"], state["valid"]
    reports = {r["scene_index"]: r for r in out.get("quality_check", [])}
    cuts = (state.get("edit_decision") or {}).get("cuts", [])
    stale = []
    for clip in out.get("video_generation", []):
        i = clip["scene_index"]
        if i not in valid.get("quality_check", []) or not clip["video_url"].startswith("studio-clip://"):
            continue
        report = reports.get(i, {})
        if inspection_issue(clip, report, cuts):
            stale.append(i)
    return stale


def save_edit(state, request):
    validate_edit(state, request)
    if not request.cuts:
        state.pop("edit_decision", None)
    else:
        state["edit_decision"] = dict(id=uuid4().hex, **request.model_dump())
    if stale := stale_inspections(state):
        state["valid"]["quality_check"] = sorted(set(state["valid"]["quality_check"]) - set(stale))
    if request.cuts and request.instruction:
        seconds = sum(c.duration for c in request.cuts)
        state["history"] += [
            dict(role="user", content=request.instruction),
            dict(role="assistant", content=f"已按剪辑台确认的版本保存 {len(request.cuts)} 段，共 {seconds:g} 秒。"
                 "分镜和原片已保留，未提交生成或导出。"),
        ]


def replacement_cuts(state, previous, replacement):
    """Keep trims relative to the old shot's in-point, including repeated uses."""
    edit = state.get("edit_decision") or {}
    changes = []
    for n, cut in enumerate(edit.get("cuts", []), 1):
        if cut["scene_index"] != replacement["scene_index"]:
            continue
        if cut["version_id"] != previous.get("version_id"):
            return {"edit_affected": True, "edit_issue": f"第 {n} 段已引用其他版本，请在剪辑台确认"}
        start = round(cut["clip_in"] - previous.get("clip_in", 0) + replacement.get("clip_in", 0), 6)
        end = round(start + cut["duration"], 6)
        if start < 0 or end > (replacement.get("source_duration") or replacement["duration"]) + .04:
            return {"edit_affected": True, "edit_issue": f"第 {n} 段需要 {start:g}–{end:g} 秒，超出候选短片范围"}
        changes.append(dict(position=n, previous_in=cut["clip_in"], clip_in=start, end=end))
    return {"edit_affected": bool(changes), "edit_changes": changes}


def updated_cuts(state, rows, changes):
    """Draft a version switch without changing the saved edit or the original cut list."""
    edit = state.get("edit_decision")
    versions = {row["scene_index"]: row["version_id"] for row in rows}
    if not edit or not any(c["scene_index"] in versions for c in edit["cuts"]):
        return []
    offsets = {change["position"]: change["clip_in"] for change in changes}
    return [{**cut, "version_id": versions.get(cut["scene_index"], cut["version_id"]),
             "clip_in": offsets.get(n, cut["clip_in"])} for n, cut in enumerate(edit["cuts"], 1)]


def follow_versions(state, rows, changes=()):
    """Re-pin only references shown in a confirmed adoption preview."""
    if cuts := updated_cuts(state, rows, changes):
        save_edit(state, EditDecision(revision=state["revision"], cuts=cuts, mix=state["edit_decision"].get("mix")))


def arrange(tracks, decision, clips):
    if not decision:
        return tracks
    lookup = {t["scene_index"]: t for t in tracks}
    media = {r["scene_index"]: r for r in clips}
    start, result = 0, []
    for cut in decision["cuts"]:
        i = cut["scene_index"]
        _validate_cut(media.get(i), cut)
        end = round(start + cut["duration"], 6)
        result.append({**lookup[i], **cut, "start": start, "end": end, "edit_id": decision["id"]})
        start = end
    return result


def timeline_issue(state, manifest_gaps=()):
    """Independently compare every cut with its current source, sound and review."""
    out = state["outputs"]
    tracks = out.get("timeline") or []
    edit = state.get("edit_decision") or {}
    cuts = edit.get("cuts") or out.get("storyboard", [])
    if not cuts or len(cuts) != len(tracks):
        return "时间线片段数与剪辑决定或分镜不一致"
    sources = {k: {row["scene_index"]: row for row in out.get(k, [])}
               for k in ("video_generation", "voiceover", "subtitles", "quality_check")}
    start = 0
    for n, (cut, track) in enumerate(zip(cuts, tracks), 1):
        i = cut["scene_index"]
        label = f"时间线第 {n} 段（第 {i} 镜）"
        if track.get("scene_index") != i:
            return label + "顺序与剪辑决定或分镜不一致"
        gap = i in manifest_gaps
        required = ("voiceover", "subtitles") if gap else sources.keys()
        if any(i not in sources[k] or i not in state["valid"].get(k, []) for k in required):
            return label + "缺少有效的上游产物"
        voice, subtitle = sources["voiceover"][i], sources["subtitles"][i]
        end = round(start + cut["duration"], 6)
        if track.get("start") != start or track.get("end") != end:
            return label + "时码或裁切时长不一致"
        if edit and (track.get("edit_id") != edit["id"] or any(track.get(k) != v for k, v in cut.items())):
            return label + "版本、裁切或转场与剪辑决定不一致"
        if (track.get("audio") != voice["audio_url"] or track.get("narration") != voice["text"]
                or track.get("voice_source") != voice.get("source")
                or track.get("voice_version") != voice.get("version_id")
                or track.get("voice_approval") != state.get("voice_approvals", {}).get(str(i))):
            return label + "旁白、试听版本或定版意见不一致"
        if track.get("text") != subtitle["text"]:
            return label + "字幕与当前版本不一致"
        if gap:
            if (track.get("source") != "missing" or track.get("clip") != f"mock://missing/{i}" or
                    track.get("file_status") != "missing"):
                return label + "缺片位置未正确标注"
            start = end
            continue
        clip, report = sources["video_generation"][i], sources["quality_check"][i]
        if (track.get("clip") != clip["video_url"] or track.get("version_id") != clip.get("version_id")
                or (not edit and track.get("clip_in", 0) != clip.get("clip_in", 0))):
            return label + "引用的片段或入点已变化"
        if (track.get("clip_hash") != report.get("sha256") or
                track.get("file_status") != report.get("file_status", "unchecked") or
                track.get("visual_check") != report.get("visual_check", "未检查画面")):
            return label + "文件或审片结论与质检记录不一致"
        start = end
    return ""
