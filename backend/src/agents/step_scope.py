"""Translate explicit canvas step numbers into a bounded debug plan."""
from __future__ import annotations

import re

from agents.shot_scope import STEP_GROUP
from graphs.studio import BY_ID, DEPS, ancestors

_RUN = re.compile(r"调试|测试|执行|运行|重跑|跑到|只跑|只做|跑第|跑完|跑全|全流程|完整流程|全部步骤")
_ENDPOINT = re.compile(r"(?:跑到|运行到|执行到|做到|推进到|只到|截至|调试到|到)(?:步骤|节点|环节)?$")
_BREAK_AFTER = re.compile(r"(?:执行完|完成)?(?:后|之后)?(?:暂停|停下|停一下|打断点|设断点|设置断点|断点)")
_BREAK_BEFORE = re.compile(r"(?:暂停在|断点(?:设在|放在|设置在|在|为|设为|[：:])?)$")
_FULL = re.compile(r"全流程|完整流程|全部步骤")
_RANGE = re.compile(r"到|至|[-~～–—]")


def _numbers(group: str) -> list[int]:
    ids = []
    last = 0
    for number in re.finditer(r"\d+", group):
        if len(number[0]) > 2 or not 1 <= int(number[0]) <= len(DEPS):
            raise ValueError(f"画布步骤范围是 01–{len(DEPS)}，请核对步骤编号。")
        current = int(number[0])
        if ids and _RANGE.search(group[last:number.start()]):
            if current < ids[-1]:
                raise ValueError("步骤区间需从小到大。单独调试多个步骤时可用顿号分隔。")
            ids.extend(range(ids[-1] + 1, current + 1))
        else:
            ids.append(current)
        last = number.end()
    return ids


def resume_step_ids(text: str) -> list[str] | None:
    if not STEP_GROUP.fullmatch(text):
        return None
    steps = list(DEPS)
    return [steps[n - 1] for n in _numbers(text)]


def numbered_steps(text: str, blocked: set[str]) -> dict | None:
    """Only exact steps, an explicit interval, or the ancestors of one endpoint.

    The caller handles shot selection and project settings. Unsupported combinations
    produce no runnable nodes, even when chat auto-execution is enabled.
    """
    # "到第11步，第5步后暂停" contains a destination and a breakpoint.
    # Keep ordinary lists such as "第10、11步" as one explicit group.
    text = re.sub(r"(?<=步)[,，](?=第?\d+步" + _BREAK_AFTER.pattern + ")", "；", text)
    groups = list(STEP_GROUP.finditer(text))
    if not groups:
        return None
    steps = list(DEPS)
    requested, endpoint, pause = set(), None, None
    try:
        for match in groups:
            before, after = text[:match.start()], text[match.end():]
            ids = _numbers(match[0])
            if len(ids) == 1 and before.endswith(("前", "最后")):
                start = 0 if before.endswith("前") else len(steps) - ids[0]
                requested.update(steps[start:start+ids[0]])
            elif _BREAK_BEFORE.search(before) or (_BREAK_AFTER.match(after) and not _ENDPOINT.search(before)):
                if len(ids) != 1 or pause is not None:
                    raise ValueError("一次调试只能设置一个执行断点。")
                pause = steps[ids[0] - 1]
            elif _ENDPOINT.search(before):
                if len(ids) != 1 or endpoint is not None:
                    raise ValueError("运行到某一步时请指定一个终点。可用“运行第 05–11 步”选择整个区间。")
                endpoint = steps[ids[0] - 1]
            else:
                requested.update(steps[i - 1] for i in ids)
        if (not _RUN.search(text) or re.search(r"[?？]|说明|什么|作用|能否|是否|可以吗|看看|查看|只看|取消|跳过|排除|除了|"
                                             r"(?:不|不要|不用|无需|禁止|别)(?:再|重新)?(?:跑|运行|执行|重跑|调试|测试|做|第?\d+步)", text)):
            details = [BY_ID[k].label + " · " + BY_ID[k].description for k in steps if k in requested | {endpoint, pause}]
            return dict(nodes=[], reply="本轮未执行步骤。" + "\n".join(details))
        full = bool(_FULL.search(text))
        if sum((full, bool(requested), bool(endpoint))) > 1:
            raise ValueError("请分别指定完整流程、要调试的步骤或一个运行终点，避免扩大范围。")
        if full:
            requested = set(steps)
        elif endpoint:
            requested = ancestors(endpoint)
        if not requested or (pause and pause not in requested):
            raise ValueError("断点需要在本次步骤内，例如“运行到第 11 步，在第 5 步后暂停”。")
        if requested.intersection(blocked):
            raise ValueError("本次步骤包含已禁止的生成环节，请缩小调试范围或明确解除限制。")
        nodes = [k for k in steps if k in requested]
        reuse = bool(endpoint or full or "复用有效" in text) and not re.search("重跑|重做|从头|不复用", text)
        detail = "按依赖运行到" + BY_ID[endpoint].label if endpoint else "按画布顺序调试"
        labels = "、".join(f"{steps.index(k) + 1:02} {BY_ID[k].label}" for k in nodes)
        reply = f"{detail}，本轮包含 {labels}。"
        if pause:
            reply += f"在{BY_ID[pause].label}后暂停。"
        return dict(nodes=nodes, reuse_valid=reuse, pause_after=pause or "", reply=reply)
    except ValueError as exc:
        return dict(nodes=[], reply=str(exc))
