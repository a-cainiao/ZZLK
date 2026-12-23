"""Observable media checks and explicit, version-specific human decisions."""
from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from services.local_edit import _input, _run, inspect_clip
from services.project_media import (
    SPEECH_RATE, matches_ratio, media_path, take_pcm, verify_take, voice_capacities, voice_frames,
)
from services.studio_assets import read_reference
from services.studio_edit import film_shots, inspection_ranges, review_covers
from services.studio_runtime import fingerprint


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    revision: int = Field(ge=0)
    target: Literal["generate_ref_images", "video_generation", "voiceover", "video_integration"]
    scene_index: int = Field(ge=0, le=60)
    verdict: Literal["approved", "rejected", "clear"]
    note: str = Field(default="", max_length=500)


def checksum(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("无法读取项目媒体文件，请先重新导入")
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise ValueError("无法读取项目媒体文件，请检查文件权限或重新导入") from exc


def verify_clip_hash(row, digest):
    """Do not transfer a version number or a human decision to different bytes."""
    review = row.get("review") or {}
    if any(value and value != digest for value in (row.get("sha256"), review.get("sha256"))):
        label = f"第 {row['scene_index']} 镜原片" if row.get("scene_index") else "候选短片"
        raise ValueError(label + "校验值发生变化，请重新导入并审片")


def narration_review(state, root=None):
    """Compare the current script with the actual versions accepted for the cut.

    Progress views use revision metadata. The delivery preview also reads the WAV
    files, because replacing a file on disk does not change the project revision.
    """
    valid, out = state["valid"], state["outputs"]
    included = set(film_shots(state))
    shots = {s["scene_index"]: s for s in out.get("storyboard", [])
             if s["scene_index"] in included and s["scene_index"] in valid.get("storyboard", [])
             and s.get("dialogue_or_voiceover", "").strip()}
    voices = {v["scene_index"]: v for v in out.get("voiceover", [])
              if v["scene_index"] in valid.get("voiceover", [])}
    pending = []
    for i, shot in shots.items():
        take, voice = state.get("voice_approvals", {}).get(str(i), {}), voices.get(i, {})
        if (take.get("verdict") != "approved" or take.get("version_id") != voice.get("version_id")
                or voice.get("review") != take or voice.get("text") != shot["dialogue_or_voiceover"]
                or take.get("audio") != voice.get("audio_url") or take.get("duration") != shot["duration"]
                or take.get("wav_frames") != voice.get("wav_frames")
                or take.get("text_hash") != fingerprint(voice["text"])):
            pending.append(i)
        elif root:
            try:
                verify_take(root, state["id"], take, voice["text"], voice["audio_url"], i)
            except (ValueError, OSError):
                pending.append(i)
    return sorted(shots), sorted(pending)


def voice_overruns(state, approved):
    """A valid audition may no longer fit after one of its occurrences was trimmed."""
    edit = state.get("edit_decision") or {}
    mix = edit.get("mix")
    if not approved or mix and not mix["narration"]:
        return []
    capacities = voice_capacities(edit.get("cuts") or state["outputs"].get("storyboard", []))
    return sorted(i for i in approved if i in capacities
                  and round(state["voice_approvals"][str(i)].get("content_seconds", 0) * SPEECH_RATE) > capacities[i])


def _inspect_range(path, video_index, start, end, result):
    length = round(end - start, 6)
    stats = _run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-ss", str(start), "-t", str(length),
                  *_input(path), "-map", f"0:{video_index}", "-an", "-vf",
                  "fps=6,scale=320:-2,blackdetect=d=0.5:pix_th=0.1,freezedetect=n=-50dB:d=1,"
                  "metadata=mode=print:file=-,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:file=-",
                  "-f", "null", "-"], timeout=90)
    if "lavfi.signalstats.YAVG=" not in stats:
        raise ValueError(f"原片 {start:g}–{end:g} 秒未解码到可用画面")
    result["samples"].extend(round(start + length * n, 3) for n in (.05, .5, .95))
    for marker, name in (("lavfi.black_start", "可能黑帧"), ("lavfi.freezedetect.freeze_start", "可能冻结")):
        positions = re.findall(re.escape(marker) + r"=([\d.]+)", stats)
        if positions:
            times = "、".join(f"{round(start + float(t), 3):g}" for t in positions[:6])
            result["warnings"].append(f"{name} · 原片 {times} 秒")


def check_clip(root, project, row, ratio, *, cuts=()):
    """Inspect each distinct source interval. Black and still shots may be intentional."""
    uri, i = row["video_url"], row["scene_index"]
    verdict = (row.get("review") or {}).get("verdict", "unchecked")
    if verdict == "approved" and not review_covers(row, cuts):
        verdict = "unchecked"
    result = dict(scene_index=i, version_id=row.get("version_id"), passed=True, structure="passed",
                  checks=["片段记录存在", "声明时长匹配"], file_status="unchecked", warnings=[],
                  visual_check={"approved": "人工通过", "rejected": "人工退回"}.get(verdict, "未检查画面"),
                  verdict=verdict, samples=[])
    if not uri.startswith("studio-clip://") or not root:
        result.update(file_status="simulated" if uri.startswith("mock://") else "unchecked")
        return result
    path = media_path(root, project, uri.removeprefix("studio-clip://"))
    result["ranges"] = inspection_ranges(row, cuts)
    try:
        digest = checksum(path)
        verify_clip_hash(row, digest)
        info = inspect_clip(path)
        result.update(sha256=digest, source_duration=info.duration, size=f"{info.width}×{info.height}",
                      has_audio=info.has_audio)
        if not matches_ratio(info.width, info.height, ratio):
            result["warnings"].append("画幅不同，合成时将保留比例并补边")
        for start, end in result["ranges"]:
            if start < 0 or end <= start or end > info.duration + .04:
                raise ValueError(f"实测原片时长无法覆盖剪辑区间 {start:g}–{end:g} 秒")
            _inspect_range(path, info.video_index, start, end, result)
        result["checks"] += ["可解码", "裁切范围有效", "黑帧与冻结抽检"]
        result["file_status"] = "passed"
    except (ValueError, RuntimeError, OSError) as exc:
        result["file_status"] = "failed"
        result["warnings"].append(str(exc) if not isinstance(exc, OSError) else "读取原片失败")
    return result


def audition_evidence(root, project, row):
    uri = row["audio_url"]
    if not uri.startswith("studio-speech://"):
        raise ValueError("请先制作实际 WAV 试听")
    path = media_path(root, project, uri.removeprefix("studio-speech://"))
    pcm = take_pcm(path, row)
    digest = checksum(path)
    if row.get("sha256", digest) != digest:
        raise ValueError("试听文件已变化，请重新配音或导入录音")
    return dict(sha256=digest, text_hash=fingerprint(row["text"]), audio=uri, duration=row["duration"],
                **({"wav_frames": row["wav_frames"]} if "wav_frames" in row else {}),
                version_id=row.get("version_id"), content_seconds=voice_frames(pcm) / SPEECH_RATE)


def previous_audition(root, state, scene, version):
    """Only the same shot, words, duration and verified file can regain a past approval."""
    if not state["settings"]["voiceover"] or scene not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成分镜并开启项目旁白配音")
    old = next((v for v in state.get("voice_versions", [])
                if v["scene_index"] == scene and v["version_id"] == version), None)
    if not old:
        raise ValueError("未找到该镜头的试听版本，请刷新后重试")
    shot = state["outputs"]["storyboard"][scene - 1]
    if old["text"] != shot["dialogue_or_voiceover"] or old["duration"] != shot["duration"]:
        raise ValueError("试听版本与当前台词或镜头时长不一致，请重新配音或导入录音")
    evidence = audition_evidence(root, state["id"], old)
    review = old.get("review")
    if review and any(review.get(k) != v for k, v in evidence.items() if k != "content_seconds"):
        raise ValueError("试听或验收记录已变化，请重新配音或导入录音")
    return {**old, "source": old.get("source") or "audition", "sha256": evidence["sha256"]}


def decide(root, state, request: Decision):
    key, i = request.target, request.scene_index
    clears_previous = (key == "voiceover" and request.verdict == "clear"
                       and str(i) in state.get("voice_approvals", {}))
    if not clears_previous and i not in state["valid"].get(key, []):
        raise ValueError("只能验收当前有效的产物")
    row = state["outputs"].get(key)
    if key != "video_integration":
        row = next((r for r in row or [] if r["scene_index"] == i), None)
    if row is None:
        raise ValueError("请先准备待验收的产物")
    decision = dict(verdict=request.verdict, note=request.note, revision=request.revision + 1)
    if request.verdict == "rejected" and not request.note:
        raise ValueError("请填写退回原因，便于定位返工范围")
    if request.verdict == "clear":
        if not row.pop("review", None) and not clears_previous:
            raise ValueError("当前产物没有可撤销的验收意见")
    else:
        project = state["id"]
        if key == "generate_ref_images":
            files = [row["first_frame_url"]] + ([row["last_frame_url"]] if row.get("last_frame_url") else [])
            if not all(url and url.startswith("studio-reference://") for url in files):
                raise ValueError("模拟帧不能标为人工审阅")
            decision["hashes"] = []
            for url in files:
                image_key = url.removeprefix("studio-reference://")
                read_reference(root, project, image_key)
                decision["hashes"].append(image_key.split(".")[0])
        elif key == "voiceover":
            decision.update(audition_evidence(root, project, row))
        elif key == "video_generation":
            if not row["video_url"].startswith("studio-clip://"):
                raise ValueError("模拟视频没有可供审阅的真实画面")
            path = media_path(root, project, row["video_url"].removeprefix("studio-clip://"))
            cuts = (state.get("edit_decision") or {}).get("cuts", [])
            decision.update(sha256=checksum(path), version_id=row.get("version_id"),
                            ranges=inspection_ranges(row, cuts))
            if request.verdict == "approved":
                if row.get("sha256", decision["sha256"]) != decision["sha256"]:
                    raise ValueError("原片校验值发生变化，请重新导入并审片")
                info = inspect_clip(path)
                if any(end > info.duration + .04 for _, end in decision["ranges"]):
                    raise ValueError("片段实际时长不足，无法覆盖本次审片区间")
        else:
            if not row.get("video_key") or row.get("simulated"):
                raise ValueError("剪辑清单不能作为 MP4 验收")
            digest = checksum(media_path(root, project, row["video_key"]))
            if digest != row.get("sha256"):
                raise ValueError("成片文件已变化，请重新导出")
            decision.update(sha256=digest, timeline_hash=row.get("timeline_hash"))
        row["review"] = decision
    if key == "voiceover":
        chosen = state.setdefault("voice_approvals", {})
        if request.verdict == "clear":
            chosen.pop(str(i), None)
        else:
            chosen[str(i)] = decision
    state.setdefault("reviews", []).append(dict(target=key, scene_index=i, **decision))
