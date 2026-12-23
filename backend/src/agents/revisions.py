"""Translate bounded shot-level instructions into inspectable field changes."""
from __future__ import annotations

import re

from graphs.studio import ShotChange
from agents.shot_scope import QUOTED, normalize, scene_indexes, target_clauses

_FIELDS = {
    "旁白": "dialogue_or_voiceover", "配音文案": "dialogue_or_voiceover", "台词": "dialogue_or_voiceover",
    "字幕": "caption", "运镜": "camera_movement", "画面描述": "description", "画面": "description",
    "标题": "title", "景别": "shot_type", "音效": "sfx", "图片提示词": "ai_visual_prompt",
    "画面提示词": "ai_visual_prompt", "提示词": "ai_visual_prompt", "时长": "duration",
}
_FIELD = "|".join(sorted(_FIELDS, key=len, reverse=True))
_ACTION = r"(?:改成|修改为|替换成|换成|改为|设置为|换为|写成|调整为|设为|替换为|用|变为|改作|改到|变成|[：:])"
_TEXT = r"""(?:[“「『"‘](?P<quoted>.*?)[”」』"’]|(?P<plain>[^；;\n]*?)(?=[，,](?:其他|其它|只|画面别动|保持|不要|不用|再|然后|不改|其余|先|第|别|字幕|台词|旁白|运镜)|[；;\n]|$))"""
_EDIT = re.compile(rf"(?P<field>{_FIELD})\s*{_ACTION}\s*{_TEXT}")
_SCENE_EDIT = re.compile(rf"(?:镜头?|个分镜|分镜)\s*{_ACTION}\s*{_TEXT}")
_CLEAR = re.compile(rf"(?:清空|移除|删掉|去掉|删除)\s*(?P<field>{_FIELD})")
_NEGATIVE = re.compile(r"(?:不要|不许|别|不需要|无需|禁止|暂不|不再)(?:将|把|更改|修改|改|动|调整)?$")
COPY_EDIT = re.compile(rf"(?:请帮我|请|帮我|再|然后)?(?:把|将)?第(\d{{1,2}})(?:个)?(?:镜头?|分镜)的?"
                       rf"(字幕|旁白|台词|配音文案){_ACTION}引文")


def delivery_edits(command: str, message: str, state: dict, included: list[int]) -> list[ShotChange]:
    """Only combine unambiguous quoted replacements with a subsequent local delivery."""
    if not COPY_EDIT.match(command):
        return []
    parts = [c for c in command.split("，") if not re.fullmatch(
        r"保留原声|不重拍|不补拍|画面别动|画面不变|(?:禁止|不要|不)生成(?:图片和视频|视频|图片)", c)]
    values = [m[0][1:-1].strip() for m in QUOTED.finditer(message)]
    matches = [COPY_EDIT.fullmatch(c) for c in parts]
    if (not all(matches) or len(values) != len(matches) or not all(values)
            or sum(part.count("引文") for part in parts) != len(values)):
        raise ValueError("请逐镜用引号写明字幕或旁白，其他修改请分开预览。尚未修改项目")
    changes = {}
    for match, value in zip(matches, values):
        i, field = int(match[1]), _FIELDS[match[2]]
        if i not in included or i not in state["valid"].get("storyboard", []):
            raise ValueError(f"第 {i} 镜缺少有效分镜或未用于本次剪辑，请先核对镜头范围")
        if (i, field) in changes:
            raise ValueError(f"第 {i} 镜有重复的{match[2]}要求，请保留一个版本")
        changes[i, field] = ShotChange(scene_index=i, field=field, value=value)
    return list(changes.values())


def feedback_edits(note: str, state: dict, included: list[int]) -> list[ShotChange]:
    """An acceptance note is data. Only explicit, quoted, in-scope text replacements are drafts."""
    shots = {s["scene_index"]: s for s in state["outputs"].get("storyboard", [])}
    task = state["director_task"]
    result = []
    for clause in target_clauses(note):
        clause = clause.strip(" ，,。；;\n")
        if not clause:
            continue
        normalized = normalize(clause)
        if clause[-1] not in '”」』"’' or not re.fullmatch(rf"(?:请)?(?:把|将)?第\d{{1,2}}(?:个)?(?:镜头?|分镜)的?"
                            rf"(?:字幕|旁白|台词|配音文案){_ACTION}引文", normalized):
            return []
        ids = scene_indexes(normalized)
        changes = direct_edits(clause, ids, list(shots.values()))
        if len(ids) != 1 or len(changes) != 1:
            return []
        change, i = changes[0], ids[0]
        step = "subtitles" if change.field == "caption" else "voiceover"
        if (change.field not in {"caption", "dialogue_or_voiceover"} or i not in included or
                i not in task["authorized"].get(step, []) or i not in state["valid"].get("storyboard", []) or
                (step == "voiceover" and task.get("export_mode") != "narration") or
                any(c.field == change.field and c.scene_index == i for c in result)):
            return []
        if shots[i].get(change.field) != change.value:
            result.append(change)
    return result


def _clean(m: re.Match) -> str:
    quoted = m["quoted"]
    return (quoted if quoted is not None else m["plain"].strip(" ，,。")).strip()


def direct_edits(message: str, selected: list[int], storyboard: list[dict]) -> list[ShotChange]:
    """Only accept edits to explicitly identified existing shots."""
    if not selected or not storyboard:
        return []
    updates: dict[tuple[int, str], str] = {}
    targets = selected
    for clause in target_clauses(message):
        assigned = scene_indexes(normalize(clause))
        if assigned:
            targets = sorted(set(assigned).intersection(selected))
        for regex in (_EDIT, _SCENE_EDIT, _CLEAR):
            for m in regex.finditer(clause):
                if _NEGATIVE.search(clause[:m.start()].rstrip()):
                    continue
                field = "description" if regex is _SCENE_EDIT else _FIELDS[m["field"]]
                value = "" if regex is _CLEAR else _clean(m)
                if regex is _SCENE_EDIT and re.match(r"^(?:仅|只)?(?:首尾帧|首帧|尾帧|参考帧|参考图)", value):
                    continue
                if regex is _SCENE_EDIT and re.match(
                    r"^(?:(?:视频)?(?:清晰度|模型|分辨率)\s*)?(?:480p|720p|1080p|4k|(?:doubao-)?seedance|mini|fast|标准版|快速版)",
                    value, re.I,
                ):
                    continue
                if regex is _SCENE_EDIT and value in {"近景", "特写", "远景", "全景", "中景", "大特写", "大远景"}:
                    field = "shot_type"
                if field == "description" and re.match(r"^\d+\s*秒", value):
                    continue
                if field == "duration":
                    seconds = re.fullmatch(r"(\d{1,3})\s*秒?", value)
                    if not seconds:
                        continue
                    value = seconds[1]
                if value or regex is _CLEAR:
                    for i in targets:
                        updates[i, field] = value
    return [ShotChange(scene_index=i, field=field, value=value) for (i, field), value in updates.items()]


def edit_goals(changes: list[ShotChange], message: str, blocked: set[str]) -> list[str]:
    fields = {x.field for x in changes}
    if re.search("只改文字|只修改文字|只保存|不运行|别运行|不要重配|不重配|(?:先不|暂不|不要|不重新)配音", message):
        return []
    tools = set()
    if fields & {"dialogue_or_voiceover", "sfx"}:
        tools.add("voiceover")
    if "caption" in fields or "voiceover" in tools:
        tools.add("subtitles")
    if fields - {"caption", "dialogue_or_voiceover", "sfx"} and re.search(
        r"(?:再|并|重新|重做|更新|生成|重生|重画|重绘|制作).{0,5}(?:参考图|首帧|尾帧|首尾帧|图片)", message
    ) and "generate_ref_images" not in blocked:
        tools.update(["asset_binding", "generate_ref_images"])
    return sorted(tools)
