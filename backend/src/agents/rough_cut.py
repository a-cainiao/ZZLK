"""Read-only, duration-constrained editing of the current, versioned cut."""
from __future__ import annotations

import math
import re
from copy import deepcopy
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from services.project_media import SPEECH_RATE, take_pcm, verify_take, voice_capacities, voice_frames
from services.studio_choices import intact_clip
from services.studio_edit import EditDecision, film_shots, review_covers, validate_edit
from services.studio_runtime import fingerprint


class RoughCut(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    revision: int = Field(ge=0)
    seconds: float = Field(ge=.2, le=1800, multiple_of=.001)


class VoiceFit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    keep_duration: bool = False


_FIT_VOICE = re.compile(
    r"^(?:请帮我|帮我|请)?(?:按|根据|配合)(?:已)?定版(?:的)?(?:旁白|配音)(?:时长)?"
    r"(?:自动)?(?:调整|延长|修复)(?:剪辑|时间线|片段)(?:时长)?(?P<options>.*)$"
)


_REQUEST = re.compile(
    r"^(?:请帮我|请|帮我)?(?:(?:把|将|用|只用|仅用|按)?(?:当前|现有|已有)?"
    r"(?P<source>整片|全片|剪辑|时间线|原片|片段|素材))?"
    r"(?:(?:自动|智能)?粗剪|(?:自动|智能)剪辑?)(?:成|为|到|至)?"
    r"(?P<seconds>\d{1,4}(?:\.\d{1,3})?)秒(?P<options>.*)$"
)


def from_message(text, message, state, root):
    if (fit := _FIT_VOICE.fullmatch(text)) and not re.search(r"[?？]|可以吗|能否|如何|怎么", text):
        fixed = False
        for clause in filter(None, re.split(r"[，,。；;]", fit["options"])):
            if re.fullmatch(r"保持(?:全片)?总时长(?:不变)?|总时长不变", clause):
                fixed = True
            elif not re.fullmatch(r"(?:禁止|不要|不|无需|暂不)(?:重新)?(?:配音|补拍|重拍|出图|生成视频|生成图片|导出MP4)", clause, re.I):
                raise ValueError(f"无法确认“{clause[:48]}”的要求。请只指定是否保持总时长，当前剪辑未修改")
        return fit_voice(state, root, VoiceFit(revision=state["revision"], keep_duration=fixed), instruction=message)
    match = _REQUEST.fullmatch(text)
    if not match or re.search(r"[?？]|可以吗|能否|如何|怎么", text):
        return None
    manifest = False
    for clause in filter(None, re.split(r"[，,。；;]", match["options"])):
        if re.fullmatch(r"(?:先|只|然后)?(?:给我)?(?:预览|看|生成|出)?剪辑清单", clause):
            manifest = True
        elif not re.fullmatch(r"(?:保留|沿用|不改)(?:原有|已)?(?:定版旁白|定版配音|顺序|混音|原片)|"
                              r"(?:禁止|不要|不|无需|暂不)(?:重新)?(?:补拍|重拍|出图|生成视频|生成图片|导出MP4)", clause, re.I):
            raise ValueError(f"无法确认“{clause[:48]}”的剪辑要求。粗剪仅调整时长，顺序、入点和混音保持不变")
    request = RoughCut(revision=state["revision"], seconds=float(match["seconds"]))
    return propose(state, root, request, instruction=message, manifest=manifest,
                   originals=match["source"] == "原片")


def allocate_time(lower: list[int], upper: list[int], target: int) -> list[int]:
    """Allocate integer time units proportionally; resolve ties by cut order."""
    remaining = target - sum(lower)
    if not remaining:
        return lower.copy()
    capacity = sum(upper) - sum(lower)
    parts = [divmod((high - low) * remaining, capacity) for low, high in zip(lower, upper)]
    result = [low + whole for low, (whole, _) in zip(lower, parts)]
    for index in sorted(range(len(parts)), key=lambda n: -parts[n][1])[:target - sum(result)]:
        result[index] += 1
    return result


def _protected_samples(state, root, i, shot, voice):
    take = state.get("voice_approvals", {}).get(str(i))
    if not take or take.get("verdict") != "approved":
        return 0
    if (not voice or voice.get("review") != take or take.get("version_id") != voice.get("version_id")
            or voice["text"] != shot.get("dialogue_or_voiceover") or shot["duration"] != take.get("duration")):
        raise ValueError(f"第 {i} 镜旁白与定版记录不一致，请先重新试听")
    path = verify_take(root, state["id"], take, voice["text"], voice["audio_url"], i)
    return voice_frames(take_pcm(path, take))


def source_cuts(state, root, originals):
    out, valid = state["outputs"], state["valid"]
    clips = {c["scene_index"]: c for c in out.get("video_generation", [])
             if c["scene_index"] in valid.get("video_generation", []) and c.get("version_id")}
    failed = {r["scene_index"] for r in out.get("quality_check", [])
              if r["scene_index"] in valid.get("quality_check", []) and r.get("file_status") == "failed"}
    simulated = False
    base = []
    for i in film_shots(state):
        clip = clips.get(i)
        if not clip or i not in valid.get("storyboard", []):
            raise ValueError(f"第 {i} 镜缺少有效分镜或片段。请先补齐，或保存仅使用已有片段的剪辑决定")
        if i in failed or (clip.get("review") or {}).get("verdict") == "rejected":
            raise ValueError(f"第 {i} 镜文件异常或已退回，请复检或换片后再剪辑")
        if clip["video_url"].startswith("mock://") and not originals:
            simulated = True
        elif not intact_clip(root, state["id"], clip):
            raise ValueError(f"第 {i} 镜缺少可用原片。请先导入或采用已有短片，不会自动补拍")
        base.append(dict(scene_index=i, version_id=clip["version_id"], clip_in=clip.get("clip_in", 0),
                         duration=clip["duration"], transition="cut", muted=False))
    edit = state.get("edit_decision") or {}
    decision = EditDecision(revision=state["revision"], cuts=deepcopy(edit.get("cuts") or base), mix=edit.get("mix"))
    validate_edit(state, decision)
    return decision, simulated


def fit_voice(state, root: Path, request: VoiceFit, *, instruction=""):
    """Fit each occurrence independently. Do not move the in-point or alter any audio."""
    decision, simulated = source_cuts(state, root, False)
    if not state["settings"]["voiceover"] or decision.mix and not decision.mix.narration:
        raise ValueError("当前剪辑未使用旁白，请先检查声音模式与旁白音量")
    out, valid = state["outputs"], state["valid"]
    shots = {s["scene_index"]: s for s in out["storyboard"]}
    clips = {c["scene_index"]: c for c in out["video_generation"]}
    voices = {v["scene_index"]: v for v in out.get("voiceover", [])
              if v["scene_index"] in valid.get("voiceover", [])}
    samples = {i: _protected_samples(state, root, i, shots[i], voices.get(i)) for i in film_shots(state)}
    if not any(samples.values()):
        raise ValueError("当前剪辑没有已定版的旁白，请先在镜头素材中确认试听")

    # arrange() rounds every edit point to six decimals. Work on that same grid
    # and check the final cumulative sample boundaries before offering the draft.
    unit = 1_000_000
    before, lower, desired = [], [], []
    start = 0
    for n, cut in enumerate(decision.cuts, 1):
        i = cut.scene_index
        old = round(cut.duration * unit)
        end = round(start + cut.duration, 6)
        available_frames = round(end * SPEECH_RATE) - round(start * SPEECH_RATE)
        start = end
        need = old if available_frames >= samples[i] else math.ceil(samples[i] * unit / SPEECH_RATE)
        if need > old:
            available = (clips[i].get("source_duration") or clips[i]["duration"]) - cut.clip_in
            if need > round(available * unit):
                raise ValueError(f"第 {n} 段（第 {i} 镜）定版旁白需 {need / unit:g} 秒，"
                                 f"原入点后仅剩 {available:g} 秒。请调整入点或更换原片，不会自动补拍")
        # Only explicitly requested fixed-length edits may borrow from silent
        # shots. Keep the existing subtitle reading allowance on every donor.
        minimum = max(old, need)
        if request.keep_duration and not samples[i] and not shots[i].get("dialogue_or_voiceover", "").strip():
            caption = (shots[i].get("caption") or "").strip()
            minimum = min(old, max(unit // 5, math.ceil(len(caption) * unit / 7)))
        before.append(old)
        lower.append(minimum)
        desired.append(max(old, need))
    if before == desired:
        raise ValueError("当前剪辑已能容纳全部定版旁白，无需延长片段")
    if request.keep_duration and sum(lower) > sum(before):
        raise ValueError(f"保持总时长还差 {(sum(lower) - sum(before)) / unit:g} 秒。"
                         "无台词片段的余量不足，请允许延长总时长或手动调整剪辑")
    lengths = allocate_time(lower, desired, sum(before)) if request.keep_duration else desired
    changes = []
    for n, (cut, old, new) in enumerate(zip(decision.cuts, before, lengths), 1):
        if new != old:
            cut.duration = new / unit
            changes.append(dict(position=n, scene_index=cut.scene_index, previous=old / unit, duration=cut.duration))
    validate_edit(state, decision)
    cuts = decision.model_dump()["cuts"]
    for i, frames in voice_capacities(cuts).items():
        if samples[i] > frames:
            raise ValueError(f"第 {i} 镜定版旁白需要更多采样空间，请手动延长片段")
    review_again = [i for i in samples if review_covers(clips[i], state.get("edit_decision", {}).get("cuts", []))
                    and not review_covers(clips[i], cuts)]
    decision.instruction = instruction or "按定版旁白调整剪辑" + ("，保持总时长" if request.keep_duration else "")
    prefix = "voice-keep:" if request.keep_duration else "voice-extend:"
    receipt = prefix + fingerprint([state["id"], decision.model_dump(exclude={"instruction"}),
                                    state.get("voice_approvals", {})])
    return dict(**decision.model_dump(), simulated=simulated, manifest=False,
                voice_fit=dict(original=sum(before) / unit, target=sum(lengths) / unit,
                               keep_duration=request.keep_duration, changes=changes,
                               review_again=review_again, receipt=receipt))


def propose(state: dict, root: Path, request: RoughCut, *, instruction="", manifest=False, originals=False):
    """Shorten each reference in place, without mutating the project or rendering."""
    decision, simulated = source_cuts(state, root, originals)
    narration = bool(decision.mix.narration) if decision.mix else state["settings"]["voiceover"]
    target = round(request.seconds * 1000)
    out = state["outputs"]
    shots = {s["scene_index"]: s for s in out["storyboard"]}
    voices = {v["scene_index"]: v for v in out.get("voiceover", [])
              if v["scene_index"] in state["valid"].get("voiceover", [])}
    samples, reading = {}, {}
    lower, preferred, upper = [], [], []
    for cut in decision.cuts:
        i = cut.scene_index
        if i not in samples:
            shot = shots[i]
            samples[i] = _protected_samples(state, root, i, shot, voices.get(i)) if narration else 0
            text = shot.get("dialogue_or_voiceover", "") if state["settings"]["voiceover"] else ""
            caption = shot.get("caption") or text
            # Match the workbench's reading-speed hints. They are preferences,
            # never grounds for dropping a line or rewriting a confirmed take.
            reading[i] = math.ceil(1000 * max(len(caption.strip()) / 7,
                                               len(text.strip()) / 5 if narration and not samples[i] else 0))
        floor = max(200, math.ceil(samples[i] * 1000 / SPEECH_RATE))
        ceiling = math.floor(cut.duration * 1000 + 1e-7)
        # A partially covered last sample may fit after rounding both
        # boundaries. Validate the exact grid after assigning all durations.
        if floor > ceiling >= 200 and math.ceil(ceiling * SPEECH_RATE / 1000) >= samples[i]:
            floor = ceiling
        if floor > ceiling:
            raise ValueError(f"第 {i} 镜定版旁白需要 {floor / 1000:g} 秒，请先延长对应片段")
        lower.append(floor)
        preferred.append(min(ceiling, max(floor, reading[i])))
        upper.append(ceiling)
    protected = sorted(i for i, n in samples.items() if n)
    if target < sum(lower):
        reason = "，并保留第 " + "、".join(map(str, protected)) + " 镜定版旁白" if protected else ""
        raise ValueError(f"保留 {len(lower)} 段{reason}，最短需要 {sum(lower) / 1000:g} 秒。请增加目标时长或调整用镜")
    if target > sum(upper):
        raise ValueError(f"当前剪辑只有 {sum(upper) / 1000:g} 秒。粗剪不延长、复制或补拍片段，请缩短目标时长")
    durations = (allocate_time(lower, preferred, target) if target <= sum(preferred)
                 else allocate_time(preferred, upper, target))
    elapsed = 0
    warnings = set()
    for cut, ms in zip(decision.cuts, durations):
        i = cut.scene_index
        # Use the same cumulative sample boundaries as the final voice track.
        if round((elapsed + ms) / 1000 * SPEECH_RATE) - round(elapsed / 1000 * SPEECH_RATE) < samples[i]:
            raise ValueError(f"第 {i} 镜旁白需要更多采样空间，请稍微延长目标时长")
        if ms < reading[i]:
            warnings.add(i)
        cut.duration = ms / 1000
        elapsed += ms
    validate_edit(state, decision)
    decision.instruction = instruction or f"按当前顺序自动粗剪到 {request.seconds:g} 秒"
    return dict(**decision.model_dump(), simulated=simulated, manifest=manifest,
                timing=dict(original=sum(upper) / 1000, target=elapsed / 1000, minimum=sum(lower) / 1000,
                            protected_voices=protected, reading_warnings=sorted(warnings)))
