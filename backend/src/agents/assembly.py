"""Draft an editable first cut from project-local candidates, without a writing or media job."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.finishing import split_request
from agents.rough_cut import allocate_time
from agents.shot_scope import QUOTED, normalize
from graphs.state import StoryboardScene
from graphs.studio import AudioMode, Settings
from services.shot_design import MAX_SHOTS
from services.studio_assets import CardID
from services.studio_choices import clip_id, probe_candidate
from services.studio_runtime import fingerprint


class Segment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)
    clip_id: CardID
    offset: float = Field(default=0, ge=0, le=1800, multiple_of=.001)
    duration: float | None = Field(default=None, ge=1, le=1800, multiple_of=.001)
    transition: Literal["cut", "fade"] = "cut"
    title: str = Field(default="", max_length=140)
    caption: str = Field(default="", max_length=1000)
    narration: str = Field(default="", max_length=1000)


class Assembly(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    revision: int = Field(ge=0)
    items: list[Segment] | None = Field(default=None, min_length=1, max_length=MAX_SHOTS)
    seconds: float | None = Field(default=None, ge=1, le=1800, multiple_of=.001)
    audio_mode: AudioMode | None = None
    instruction: str = Field(default="", max_length=4000)


_SOURCE = re.compile(
    r"(?:请帮我|帮我|请)?(?:把|将|用|按|从|只用|仅用)?(?:已导入的?|现有的?|全部的?|所有的?)?"
    r"(?:(?:按)?导入顺序|第?(?P<order>\d{1,4}(?:[、和]第?\d{1,4})*)段)?"
    r"(?:本地)?(?:候选短片|候选片|候选视频|素材短片)(?:按导入顺序)?"
    r"(?:直接|自动)?(?:建|建立|创建|生成|制作|排|设计|整理成)(?:一版|一份)?分镜(?:表)?"
)
_AMOUNT = r"(\d{1,4}(?:\.\d{1,3})?)秒"
_LINE = re.compile(r"第(\d{1,2})(?:个)?(?:镜头?|分镜)的?(字幕|旁白|台词|标题)(?:写成|用|为|改为|[：:])?引文")


def _candidates(state):
    rows = state.get("asset_clips", [])
    if not rows:
        raise ValueError("请先在剪辑台批量导入候选短片，再按素材建分镜")
    return rows


def from_chat(root, state, message, limits):
    text = normalize(message)
    if not re.match(r"(?:请帮我|帮我|请)?(?:把|将|用|按|从|只用|仅用|第|候选|素材短片)", text):
        return None
    if not re.search(r"(?:候选短片|候选片|候选视频|素材短片).{0,10}(?:建|建立|创建|生成|制作|排|设计|整理成)(?:一版|一份)?分镜", text):
        return None
    command, delivery = split_request(message, limits, creating_shots=True)
    clauses = list(filter(None, re.split(r"[，,。；;！!]", normalize(command))))
    match = _SOURCE.fullmatch(clauses[0])
    if not match:
        raise ValueError("请说明要使用的候选顺序，例如“按第 2、1 段候选短片建分镜”。本次未修改项目")
    clips = _candidates(state)
    order = ([int(i) for i in re.split(r"[、和]第?", match["order"])] if match["order"]
             else list(range(1, len(clips) + 1)))
    if any(i < 1 or i > len(clips) for i in order):
        raise ValueError(f"候选编号超出范围。请按导入顺序选择第 1 至 {len(clips)} 段")
    target = length = None
    modes = {delivery.audio} if delivery and delivery.audio != "auto" else set()
    quoted = [m[0][1:-1].strip() for m in QUOTED.finditer(message)]
    lines = {}
    transition = "cut"
    for clause in clauses[1:]:
        if total := re.fullmatch(r"(?:自动)?(?:粗剪到|剪到|剪成|总长|总时长|时长)" + _AMOUNT, clause):
            if target is not None or length is not None:
                raise ValueError("请在目标总长和逐段长度中选择一项")
            target = float(total[1])
        elif each := re.fullmatch(r"每段(?:截取|取)(?:前)?" + _AMOUNT, clause):
            if target is not None or length is not None:
                raise ValueError("请在目标总长和逐段长度中选择一项")
            length = float(each[1])
        elif line := _LINE.fullmatch(clause):
            shot = int(line[1])
            field = {"标题": "title", "字幕": "caption"}.get(line[2], "narration")
            if not quoted or not quoted[0] or field in lines.setdefault(shot, {}):
                raise ValueError(f"第 {shot} 镜{line[2]}需要一条非空引文，请核对后重试")
            lines[shot][field] = quoted.pop(0)
            if field == "narration":
                modes.add("narration")
        elif clause == "淡入淡出":
            transition = "fade"
        elif clause in {"保留原声", "仅原声", "不要配音", "不配音"}:
            modes.add("source")
        elif clause in {"配音", "旁白", "自动配音", "本地配音"}:
            modes.add("narration")
        elif clause in {"静音", "全片静音"}:
            modes.add("silent")
        elif clause in {"仅背景音乐", "仅配乐"}:
            modes.add("music")
        elif not re.fullmatch(r"(?:禁止|不要|不|无需|暂不)(?:重新)?(?:补拍|重拍|出图|生成图片和视频|生成视频|生成图片|导出(?:MP4)?)", clause, re.I):
            raise ValueError(f"无法确认“{clause[:48]}”的要求。请核对顺序、时长和声音，或在草稿中逐段调整")
    if len(modes) > 1:
        raise ValueError("声音要求冲突，请指定一种声音模式")
    if quoted or sum(len(values) for values in lines.values()) != text.count("引文"):
        raise ValueError("请逐镜用引号标明台词、字幕或标题")
    request = Assembly(revision=state["revision"], instruction=message, seconds=target,
                       audio_mode=next(iter(modes), None),
                       items=[Segment(clip_id=clip_id(clips[i - 1]), duration=length, transition=transition)
                              for i in order])
    draft = propose(root, state, request, lines=lines)
    if delivery:
        draft["delivery"] = delivery
    return draft


def _segments(root, state, request):
    """Resolve durations from actual files. Split long sources on a millisecond grid."""
    items = request.items or [Segment(clip_id=clip_id(c)) for c in _candidates(state)]
    if len(items) > MAX_SHOTS:
        raise ValueError(f"每次最多创建 {MAX_SHOTS} 镜，请先选择所需的候选短片")
    probes, sources, available = {}, [], []
    for position, item in enumerate(items, 1):
        try:
            row = probe_candidate(root, state, item.clip_id, probes)
        except ValueError as exc:
            raise ValueError(f"第 {position} 段 · {exc}") from exc
        room = round(row["source_duration"] * 1000) - round(item.offset * 1000)
        duration = room if item.duration is None else round(item.duration * 1000)
        if duration < 1000 or duration > room:
            raise ValueError(f"第 {position} 段需至少 1 秒，且不能超过原片可用范围。"
                             f"入点 {item.offset:g} 秒后可用 {max(0, room)/1000:g} 秒")
        sources.append(row)
        available.append(duration)
    total = sum(available) if request.seconds is None else round(request.seconds * 1000)
    if total < 1000 * len(items) or total > min(sum(available), 1800000):
        raise ValueError(f"保留 {len(items)} 段需要 {len(items)} 至 {min(sum(available), 1800000)/1000:g} 秒，"
                         "不会丢弃、延长或补拍片段")
    lengths = allocate_time([1000] * len(items), available, total)
    expanded = []
    for item, data, length in zip(items, sources, lengths):
        parts = (length + 59999) // 60000
        if len(expanded) + parts > MAX_SHOTS:
            raise ValueError(f"每镜最长 60 秒。拆分后超过 {MAX_SHOTS} 镜，请缩短总长或减少片段")
        if parts > 1 and (item.caption or item.narration):
            raise ValueError("单段超过 60 秒时请先拆分，再逐镜填写旁白和字幕")
        pos = round(item.offset * 1000)
        title = item.title or re.sub(r"\.(?:mp4|mov|webm|mkv)$", "", data["description"], flags=re.I).strip()[:140]
        title = title or "候选短片"
        for n in range(parts):
            ms = length // parts + int(n < length % parts)
            part_title = title if parts == 1 else f"{title[:125]} · {n+1}/{parts}"
            segment = item.model_copy(update=dict(offset=pos / 1000, duration=ms / 1000, title=part_title))
            expanded.append((segment, data))
            pos += ms
    return expanded, total / 1000


def _settings(state, count, duration, mode):
    previous = state["settings"]
    changes = dict(scene_count=count, duration_seconds=duration, audio_mode=mode)
    if (any(i > count for c in state.get("assets", []) for i in c["scene_indexes"])
            or any(i > count for m in state.get("memory_context", {}).values() for i in m.get("scene_indexes", []))
            or any(i > count for key in ("frame_overrides", "video_overrides") for i in previous[key])):
        raise ValueError("现有素材卡、记忆或逐镜参数引用了新分镜以外的镜号，请先核对适用范围")
    sources = {**previous["design_sources"], **{k: "manual" for k, v in changes.items() if previous[k] != v}}
    return Settings.model_validate({**previous, **changes, "voiceover": mode == "narration", "design_sources": sources})


def propose(root, state, request: Assembly, *, lines=None):
    if (set(state["outputs"]) - {"brief", "outline_gen", "story_gen", "key_elements"}
            or state.get("edit_decision") or any(state.get("locks", {}).values())):
        raise ValueError("项目已有分镜或镜头产物。请使用批量匹配或剪辑台调整，已保留原制作结果")
    if (state.get("run") or {}).get("pending"):
        raise ValueError("项目还有任务待继续。请先处理原任务，已保留当前检查点")
    expanded, duration = _segments(root, state, request)
    # Numbered copy belongs to the resulting timeline, including any
    # splits of long files and repeated references to the same original.
    for i, fields in (lines or {}).items():
        if not 1 <= i <= len(expanded):
            raise ValueError("文案镜号超出了本次分镜范围，请检查剪辑顺序")
        segment, source = expanded[i - 1]
        expanded[i - 1] = (Segment.model_validate({**segment.model_dump(), **fields}), source)
    items = [item for item, _ in expanded]
    spoken = any(item.narration for item in items)
    default = state["settings"]["audio_mode"]
    mode = request.audio_mode or ("narration" if spoken else "source" if default == "narration" else default)
    if mode != "narration" and spoken:
        raise ValueError("草稿含旁白，请选择旁白模式或明确移除旁白文字")
    notes, issues = [], []
    if mode == "narration" and not spoken:
        issues.append("请先为需要配音的镜头填写旁白。不会将文件名或素材说明当作台词")
    if mode == "music" and not state["settings"].get("music_key"):
        notes.append("导出前请先导入背景音乐")
    if mode == "source" and (silent := [str(i) for i, (_, row) in enumerate(expanded, 1) if not row["has_audio"]]):
        notes.append("第 " + "、".join(silent) + " 镜没有原声")
    shots, clips, cuts = [], [], []
    for i, (item, source) in enumerate(expanded, 1):
        # The storyboard uses whole seconds. The edit always holds the exact
        # source interval and is authoritative for QC, subtitles and delivery.
        seconds = int(item.duration)
        shot = StoryboardScene(scene_index=i, duration=seconds, title=item.title,
                               description=source["description"], shot_type="", camera_movement="",
                               caption=item.caption, dialogue_or_voiceover=item.narration,
                               editing_note=f"候选短片 · 原片 {item.offset:g}–{item.offset + item.duration:g} 秒")
        version = fingerprint([state["id"], request.revision, i, source, item.offset, seconds])[:32]
        shots.append(shot.model_dump())
        clips.append(dict(**source, scene_index=i, version_id=version, clip_in=item.offset, duration=seconds))
        cuts.append(dict(scene_index=i, version_id=version, clip_in=item.offset, duration=item.duration,
                         transition=item.transition, muted=False))
    settings = _settings(state, len(shots), sum(s["duration"] for s in shots), mode)
    stale = []
    if any(getattr(settings, k) != state["settings"][k] for k in ("scene_count", "duration_seconds", "audio_mode")):
        stale = [k for k in ("brief", "outline_gen", "story_gen", "key_elements")
                 if state["valid"].get(k) and state.get("origins", {}).get(k) != "manual"]
        if stale:
            notes.append("时长、镜数或声音模式有变化。保留上游原稿，标记自动制作的内容待更新")
    normalized = Assembly(revision=request.revision, items=items, audio_mode=mode, instruction=request.instruction)
    result = dict(request=normalized.model_dump(), settings=settings.model_dump(), shots=shots, clips=clips,
                  cuts=cuts, duration=duration, stale=stale, notes=notes, issues=issues, images=0, videos=0)
    result["receipt"] = fingerprint(["assembly", state["id"], result])
    return result
