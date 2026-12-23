"""Parse explicit, non-destructive mix changes against a versioned cut."""
from __future__ import annotations

import re

from agents.shot_scope import scene_indexes

_TRACKS = {"原声": "source", "旁白": "narration", "配音": "narration", "背景音乐": "music", "配乐": "music"}
_LEVEL = re.compile(r"(原声|旁白|配音|背景音乐|配乐)(?:的?音量)?(?:调到|调至|调为|改成|改为|设为|设置为|[：:])?(\d{1,3})[%％]")
_DUCK = re.compile(r"(?:在?旁白(?:出现|播放|响起)?时)?(取消|关闭|开启|打开|不要)?(?:自动)?压低(?:背景音乐|配乐)")
_SHOTS = r"第\d{1,3}(?:(?:、|和|到|至|-)第?\d{1,3})*个?(?:镜头?|分镜)的?"
_MUTE = re.compile(rf"(?:(静音|恢复)({_SHOTS})原声|({_SHOTS})原声(静音|恢复)|({_SHOTS})(静音|恢复)原声)")
_PREFIX = re.compile(r"^(?:请帮我|请|帮我)?(?:把|将)?(?:全片)?")


def _clauses(text):
    return [_PREFIX.sub("", c) for c in re.split(r"[，,。；;]", text) if c]


def requested(text):
    """Do not interpret dialogue, questions or a new project's creative brief as a mix."""
    first = _PREFIX.sub("", re.split(r"[，,。；;]", text, 1)[0])
    return bool(re.match(r"(?:混音[：:]|调整混音[：:]|(?:原声|旁白|配音|背景音乐|配乐)[^，,。；;]*[%％])", first)
                or _MUTE.fullmatch(first) or _DUCK.fullmatch(first)
                or re.match(_SHOTS + r"(?:原声|旁白|配乐).*[%％]", first))


def apply(text, settings, cuts, previous):
    """Mutate draft cuts only. Track levels are global, source mutes apply per occurrence."""
    mode = settings["audio_mode"]
    if mode in {"music", "silent"}:
        raise ValueError("混音需要保留原声或旁白配音模式。请先在项目参数中选择声音方式")
    before = previous or dict(source=100 if mode == "source" else 0, narration=100 if mode == "narration" else 0,
                              music=0, duck=True)
    updates, mutes = {}, {}

    def assign(target, key, value):
        if key in target and target[key] != value:
            raise ValueError("同一音轨或镜头收到不同的混音要求，请核对后再试")
        target[key] = value

    for clause in _clauses(text):
        clause = re.sub(r"^(?:调整)?混音[：:]", "", clause)
        if level := _LEVEL.fullmatch(clause):
            if int(level[2]) > 200:
                raise ValueError("音量需为 0% 至 200% 的整数")
            assign(updates, _TRACKS[level[1]], int(level[2]))
        elif mute := _MUTE.fullmatch(clause):
            ids = scene_indexes(mute[2] or mute[3] or mute[5])
            if not ids or set(ids) - {c["scene_index"] for c in cuts}:
                raise ValueError("指定的原声镜头不在当前剪辑中，请先核对用镜")
            for i in ids:
                assign(mutes, i, (mute[1] or mute[4] or mute[6]) == "静音")
        elif duck := _DUCK.fullmatch(clause):
            assign(updates, "duck", duck[1] not in {"取消", "关闭", "不要"})
        elif not re.fullmatch(r"(?:不改|保留)(?:原有)?(?:画面|剪辑|字幕|顺序|裁切)|(?:禁止|不|无需)(?:重拍|补拍|生成视频|生成图片)", clause):
            raise ValueError(f"无法确认“{clause[:48]}”的混音要求。请给出全片音量百分比，或指定镜号静音原声")
    mix = {**before, **updates}
    if mutes and not mix["source"]:
        raise ValueError("全片原声音量为 0%，请先指定原声音量，再逐镜静音或恢复")
    if updates.get("duck") and not (mix["music"] and mix["narration"]):
        raise ValueError("自动压低需要同时启用旁白和配乐")
    changes = dict(before=before, muted=[], unmuted=[])
    for n, cut in enumerate(cuts, 1):
        mute = mutes.get(cut["scene_index"])
        if mute is not None and mute != cut["muted"]:
            cut["muted"] = mute
            changes["muted" if mute else "unmuted"].append(n)
    if not (mix["music"] or mix["narration"] or mix["source"] and any(not c["muted"] for c in cuts)):
        raise ValueError("剪辑中所有音轨都将静音，请保留一条音轨，或在项目参数中明确选择静音")
    if mix == before and not (changes["muted"] or changes["unmuted"]):
        raise ValueError("当前剪辑已经采用这些混音设置，未修改项目")
    return (mix if updates else previous), changes
