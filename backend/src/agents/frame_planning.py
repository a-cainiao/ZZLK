"""Read-only shot reviews and explicit frame settings. No model or media dispatch."""
from __future__ import annotations

import re

from agents.shot_scope import scene_indexes
from services.shot_design import FIRST, MAX_IMAGES_PER_RUN, PAIR, frame_decision, shot_design

_SUBJECT = re.compile(r"参考(?:图|帧)|首帧|尾帧|要素|素材绑定|用图|配图|基准图")
_QUESTION = re.compile(
    r"是否|会不会|要不要|有必要|没必要|需要吗|什么|哪(?:些|几|个|一)|为什么|多少|几张|"
    r"先后|顺序|之前吗|之后吗|有没有遗漏|漏掉了|[吗呢？?]$|"
    r"(?:查看|检查|核对|分析|预估|看看|复核|统计|列出|建议一下).{0,12}(?:图|帧|要素|素材绑定)")
_AUTO = re.compile(r"自动(?:判断|选择|决定|分配)|智能选择|按需|按镜头判断|按建议|采用建议|跟随建议")
_REST = re.compile(r"其余|剩下|其他|其它|全片|全部|默认|所有镜头")
_NO_END = re.compile(r"(?:不要|不用|无需|取消|去掉|不需要|不生成|不做)(?:再)?(?:生成)?尾帧")
_IMAGE_LIMIT = re.compile(
    r"(?:生图|出图|图片生成|生成图片|参考图|参考帧|图片).{0,8}(?:上限|限额|额度|最多(?:能|可以)?(?:生成|做|出)?几张)|"
    r"(?:每次|单次|一轮|一次|每轮).{0,5}最多(?:可以|能)?(?:生成|出|做|生)?(?:多少|几|\d+)张(?:图片?|参考图|参考帧)"
)


def is_limit_request(text: str) -> bool:
    return bool(_IMAGE_LIMIT.search(text))


def limit_report(context: dict, plan: dict) -> str:
    """Budget changes require the user's settings action, even with auto-execution on."""
    limit = context.get("image_limit", 0)
    current = f"当前每次真实生图上限为 {limit} 张。" if limit else "当前真实生图已关闭。"
    shots = context.get("storyboard", [])
    if shots:
        decisions = [frame_decision(plan, shot["scene_index"], shot) for shot in shots]
        total = sum(row["count"] for row in decisions)
        suggested = sum(2 if row["recommended"] == PAIR else 1 for row in decisions)
        current += f"全片 {len(shots)} 镜，当前设置共 {total} 张，按建议为 {suggested} 张。"
    if context.get("can_configure", True):
        current += f"在「设置 → 图片与视频」或「执行预览 → 调整生图上限」填写 0 至 {MAX_IMAGES_PER_RUN} 的整数，填 0 关闭。"
    else:
        current += "此工作台由服务端管理，请在环境配置中调整 MEDIA_MAX_REAL_IMAGES。"
    return current + "上限只统计本次新增的图片，提交前请核对预览。本次未修改设置，也未生成图片。"


def is_design_question(text: str) -> bool:
    return bool(_SUBJECT.search(text) and _QUESTION.search(text))


def is_continuity_question(text: str) -> bool:
    return bool(re.search(r"一致性|不一致|不一样|穿帮|主体漂移|接不上|连续性|跨镜基准", text)
                and re.search(r"检查|核对|复核|分析|为什么|怎么|如何|有没有|是否|[吗呢？?]$", text))


def continuity_report(context: dict) -> str:
    valid = context.get("valid", {}).get("generate_ref_images", [])
    frames = [r for r in context.get("outputs", {}).get("generate_ref_images", [])
              if r["scene_index"] in valid]
    unanchored = [str(r["scene_index"]) for r in frames
                  if r.get("generation_metadata", {}).get("asset_reference_count") == 0]
    lines = ["已检查项目绑定和参考帧记录，未识别图中内容。"]
    if unanchored:
        lines.append("第 " + "、".join(unanchored) + " 镜生成时没有输入素材基准图。")
    lines.extend(w for w in context.get("review", {}).get("warnings", []) if "共用基准图" in w)
    if not frames:
        lines.append("可先在素材库确定角色三视图与常驻场景全景，再按入画要素自动绑定。")
    lines.append("选一张主体清晰的图，在「镜头素材」中设为跨镜基准。固定身份、数量和材质，"
                 "把姿态、形态等允许变化的细节交给分镜。先试一镜，核对画面后再做其余镜头。"
                 "首尾帧只用于控制单镜的起止状态。本次未修改素材或生成媒体。")
    return "\n".join(lines)


def report(context: dict, plan: dict) -> str:
    shots = context.get("storyboard") or []
    intro = "先从完整剧本提取要素，再设计分镜、绑定素材，最后按镜头生成参考帧。"
    if not shots:
        return intro + "常规镜头用首帧，有明确终态或精确衔接要求时再用首尾帧。"
    rows = shot_design({"valid": {"storyboard": [s["scene_index"] for s in shots]},
                        "outputs": {**context.get("outputs", {}), "storyboard": shots},
                        "assets": context.get("_cards", []), "settings": plan})
    lines = []
    for row in rows:
        names = "、".join(row["asset_names"]) or "未关联要素，请核对"
        mode = "首尾帧" if row["recommended"] == PAIR else "仅首帧"
        lines.append(f"第 {row['scene_index']} 镜 · 建议{mode} · {row['advice'].rstrip('。')}。{names}")
    current = sum(r["count"] for r in rows)
    suggested = sum(2 if r["recommended"] == PAIR else 1 for r in rows)
    ready = len(context.get("valid", {}).get("generate_ref_images", []))
    return (intro + f"\n当前设置共 {current} 张，按建议为 {suggested} 张。已完成参考帧步骤的有 {ready} 镜。"
            "本次未生成图片。\n" + "\n".join(lines)[:4550] +
            "\n可在「分镜与时间线」调整，或说“参考帧按建议设置，先不出图”。")


def normalize_end_choice(text: str) -> str:
    # A request for first frames without end frames is not a ban on all images.
    return _NO_END.sub("仅首帧", text)


def frame_choice(clause: str) -> str:
    if _AUTO.search(clause) and re.search("帧|参考图", clause):
        return "auto"
    if "尾帧" in clause:
        return PAIR
    return FIRST if "首帧" in clause else ""


def choices(positive: str, selected: list[int], plan: dict) -> tuple[dict, bool]:
    """Resolve per-shot clauses separately from a project-wide default."""
    mode = frame_choice(positive)
    if not mode:
        return {}, False
    assigned = {}
    default = ""
    # A comma inside a numbered list isn't a clause boundary.
    for clause in re.split(r"[；;。]|(?<!\d)[，,]|[，,](?!第?\d)", positive):
        choice = frame_choice(clause)
        if not choice:
            continue
        ids = set(scene_indexes(clause)).intersection(selected)
        if ids:
            assigned.update(dict.fromkeys(ids, choice))
        elif _REST.search(clause):
            default = choice
    if default or not selected:
        plan.update(frame_mode=default or mode, frame_overrides={})
    elif not assigned:
        assigned = dict.fromkeys(selected, mode)
    return assigned, bool(default)


def apply_choices(plan: dict, assigned: dict, storyboard: list[dict]):
    shots = {r["scene_index"]: r for r in storyboard}
    for i, choice in assigned.items():
        if choice == "auto" and plan["frame_mode"] == "auto":
            plan["frame_overrides"].pop(i, None)
        else:
            plan["frame_overrides"][i] = (
                frame_decision(plan, i, shots.get(i))["recommended"] if choice == "auto" else choice
            )


def settings_only(text: str, positive: str) -> bool:
    if not frame_choice(positive):
        return False
    if re.search(r"生成|生图|出图|制作|重做|重跑|重绘|补.{0,12}帧|做(?:首|尾|参考)|跑到|执行|全流程|配音|剪辑|导出|剧本|大纲", positive):
        return False
    return bool(_NO_END.search(text) or re.search(
        r"设置|设为|采用|改为|改成|改用|换为|换成|切换|只用|仅用|使用|按建议|不(?:要)?(?:生成(?:图|参考)|生图|出图)|(?:镜头?|分镜)用", text))
