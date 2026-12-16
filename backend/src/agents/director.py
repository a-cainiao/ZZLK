"""Conversation planner for the video studio. Only the executor may run tools."""
from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from agents.revisions import direct_edits, edit_goals
from agents import frame_planning, video_planning
from agents.auto_brief import extract_explicit
from agents.creative_intent import creative_instruction, creative_topic
from agents.project_review import director_read
from agents.shot_scope import normalize as _normalize, scene_indexes as _scene_indexes
from graphs.studio import BY_ID, DEPS, DOWNSTREAM, ShotChange
from services.asset_matching import mentioned_cards, suggest_links
from services.shot_design import FIRST, PAIR, element_catalog


class Suggestion(BaseModel):
    nodes: list[str] = Field(default_factory=list, max_length=32)
    inspect: list[Literal["outline_gen", "story_gen", "storyboard", "recent_runs", "review", "asset_library"]] = Field(
        default_factory=list, max_length=6)
    scene_indexes: list[int] = Field(default_factory=list, max_length=60)
    reply: str = Field(default="", max_length=1200)
    changes: list[ShotChange] = Field(default_factory=list, max_length=120)


# Use the executor's graph for dependency resolution and the tool allowlist.
# These patterns identify goals, not execution order.
_GOALS = {
    "brief": r"需求|主题|创意|策划|制作方案",
    "outline_gen": r"大纲|提纲",
    "story_gen": r"故事|剧本|(?<!分镜)脚本|文案",
    "key_elements": r"关键元素|角色设定|人物设定|角色提取|提取要素|要素提取",
    "storyboard": r"分镜|镜头设计|镜头脚本|故事板|镜头规划",
    "asset_binding": r"素材绑定|绑定素材|匹配素材|素材匹配",
    "generate_ref_images": r"首尾帧|首帧|尾帧|参考图|参考帧|生图|出图|做图|生成图片|关键帧|\d+张图",
    "video_generation": r"视频生成|生成视频|生成(?:一个|一段)?测试视频|视频片段|生视频|图生视频|视频渲染",
    "quality_check": r"质检|审片|质量检查",
    "voiceover": r"配音|旁白|重配|配声|配上声音|配个音|画外音|试听",
    "subtitles": r"字幕",
    "timeline": r"时间线|剪辑|混音",
    "video_integration": r"合成|整合|导出|成片",
    "asset_management": r"归档|入库|全流程|完整流程|全部流程|全部跑完|自动完成|自动制作|完整视频|从头到尾|一键完成|一键成片|自动成片",
}
_NEGATIVE = re.compile(r"(?:不再|不要|不能|不许|不需要|禁止|暂停|取消|别|暂不|不做|不生成|不生|不出(?!镜|现|场)|不改|不动|不用|跳过|无需|避免)[^，,。；;\n]*")
_QUERY = re.compile(r"总结|汇总|进度|做到了哪|做到哪|哪些步骤|有什么功能|怎么用|如何|为什么|只讨论|仅分析|先分析|只规划")
_CONTINUE = re.compile(r"^(?:请|帮我)?(?:继续|下一步|接着做|往下跑|继续执行|继续运行|继续下一步)[。！!，,]*$")
_EXPORT = re.compile(r"(?:导出|合成|剪辑|拼接).*?(?:mp4|本地|现有|已有|导入|上传|原片)|"
                     r"(?:本地|离线|现有|已有|上传|导入|原片).*?(?:导出|合成|拼接|剪辑)", re.I)


def _new_brief(message: str, *, allow_bare: bool) -> str:
    """Require a clear new subject, except for a bare topic on a fresh project."""
    opening = _NEGATIVE.sub("", re.split(r"[，,。；;\n]", _normalize(message), maxsplit=1)[0])
    if (not opening or _scene_indexes(opening) or re.search("[?？]", opening) or
            re.search(r"重做|重跑|重新生成|导出|继续|只给|仅给|现有|已有|当前|这(?:个|一)?镜", opening)):
        return ""
    declared = re.search(r"主题(?:[是为：:]|改成|改为)|(?:拍|创作|制作|创建|做|设计|生成).+?(?:视频|短片|宣传片|纪录片|广告|故事)|"
                         r".+(?:宣传片|短片|广告片|纪录片)$", opening)
    if not declared and (not allow_bare or len(opening) < 3 or _goals(opening, []) or not creative_topic(opening)):
        return ""
    # Keep the rest of the creative direction for later steps, even after the
    # original chat instruction is no longer part of an execution plan.
    content = creative_instruction(message)
    topic = creative_topic(content)
    return content if topic and topic not in {"整支", "完整", "全部", "一段", "一支"} else ""


def _restrictions(messages: list[str]) -> set[str]:
    """Keep previous media opt-outs on 'continue' until explicitly superseded."""
    blocked = set()
    for text in messages:
        if (frame_planning.is_limit_request(text) or frame_planning.is_design_question(text)
                or frame_planning.is_continuity_question(text)):
            continue
        text = frame_planning.normalize_end_choice(text)
        for key, resource in (("generate_ref_images", r"图|帧"), ("video_generation", r"视频|成片|短片|影片")):
            positive = _NEGATIVE.sub("", text)
            if ((re.search(_GOALS[key], positive) and not frame_planning.settings_only(text, positive))
                    or re.search(r"(?:允许|恢复|开启|现在可以).{0,6}(?:" + resource + ")", positive)):
                blocked.discard(key)
            if any(re.search(resource, m.group()) for m in _NEGATIVE.finditer(text)):
                blocked.add(key)
    return blocked


def _suggest(message: str, context: dict, tools: dict) -> Suggestion:
    from graphs.nodes.common import load_prompt
    from services.llm import get_llm_service, render_prompt

    prompt = load_prompt("director")
    project = {k: context.get(k) for k in ("user_request", "duration_seconds", "scene_count", "completed", "voiceover", "audio_mode", "ratio", "style", "requirements", "audience", "assets", "valid", "frame_mode", "frame_overrides")}
    if "key_elements" in context.get("completed", []):
        project["key_elements"] = element_catalog(context.get("outputs", {}).get("key_elements", []))
    project["history"] = [
        {"role": item.get("role"), "content": str(item.get("content", ""))[:600]}
        for item in context.get("history", [])[-8:]
    ]
    project["memory"] = context.get("memory", [])
    project["canvas_selection"] = {key: context.get(key, []) for key in ("selected_nodes", "selected_shots")}
    project["storyboard"] = [{"scene_index": r["scene_index"], "title": r.get("title")}
                             for r in context.get("storyboard", [])]
    reads = project["observations"] = {}
    llm = get_llm_service()
    for turn in range(3):
        project["remaining_read_rounds"] = 2 - turn
        suggestion = llm.invoke_model(
            system_prompt=prompt.system,
            user_prompt=render_prompt(prompt.user, {
                "tools": json.dumps(tools, ensure_ascii=False),
                "project": json.dumps(project, ensure_ascii=False),
                "message": message,
            }),
            purpose="director",
            schema=Suggestion,
        )
        if not suggestion.inspect:
            return suggestion
        new = [tool for tool in suggestion.inspect if tool not in reads]
        if not new or turn == 2:
            return Suggestion(reply="已达到本轮查阅上限。请指定要处理的步骤或镜头。")
        for tool in new:
            reads[tool] = director_read(tool, context)
            context.setdefault("inspected", []).append(tool)


def _goals(text: str, indexes: list[int]) -> list[str]:
    # A named endpoint takes precedence over incidental words in the theme.
    endpoint = re.search(r"(?:跑到|运行到|执行到|做到|截至|停在|只到|推进到|完成到|先给我?|先只做)([^，,。；;]+)$", text)
    focus = endpoint[1] if endpoint else text
    goals = [key for key, pattern in _GOALS.items() if re.search(pattern, focus) or key in focus]
    if "asset_management" in goals or "video_integration" in goals:
        return [goals[-1]]
    if "voiceover" in goals and "subtitles" not in goals and re.search(r"重配|只改|只做|只给|只为", focus):
        return ["voiceover"]
    if "voiceover" in goals and "storyboard" in goals and indexes:
        goals.remove("storyboard")
    if not goals and indexes and re.search(r"改|换|重做|调整|优化|重写|重绘|变成", text):
        return ["storyboard"]
    if not goals and re.search(r"设计|规划|拍|制作|做一|做个|个镜头", text):
        return ["storyboard"]
    # Separate image and audio requests can be made in one turn.
    visual = [n for n in goals if n not in ("voiceover", "subtitles")]
    audio = [n for n in goals if n in ("voiceover", "subtitles")]
    return visual[-1:] + audio[-1:]


def _resolve(goals: list[str], completed: set[str], blocked: set[str]) -> list[str]:
    """Use existing versions, stop at excluded tools and never imply running their descendants."""
    pending = set()

    def include(node: str) -> bool:
        if node in completed and node not in goals:
            return True
        if node in blocked or not all(include(dep) for dep in DEPS[node]):
            return False
        pending.add(node)
        return True

    for goal in goals:
        include(goal)
    return [node for node in DEPS if node in pending]


def library_command(message: str, cards: list[dict]) -> dict | None:
    """Explicit library actions are local. They never dispatch a production plan."""
    text = _normalize(message).strip("。！!")
    if re.fullmatch(r"(?:请|帮我|请帮我)?(?:(?:按照?|根据|从)剧本(?:里|中)?)?(?:一键|自动|批量)?(?:收录|补齐|新建|创建)(?:剧本中?的?)?"
                    r"(?:所有|全部)?(?:缺失|缺少|缺|未收录)的?素材(?:卡|草稿)?(?:[，,]不(?:生成图片|出图|生图))?", text):
        return {"collect": True}
    if _QUERY.search(text) or re.search(r"[？?]|吗$|不要连|别连|不连|不要打开", text):
        return None
    positive = _NEGATIVE.sub("", text)
    target = re.search(r"(?:连到|连接到?|连入|连上)(?:生成|写|创作|直接生成|直接)?(剧本|视频|短片)", positive)
    direct = "素材" in positive and re.search(r"直接(?:生成|制作|出|做)?(?:\d+秒)?(?:短片|视频)", positive)
    # A turnaround belongs to the character card. It must not fall through to
    # the ordinary frame planner even when automatic execution is on.
    design = re.search(r"(?:预览|准备|制作|创建|生成|绘制|画|做|设计).{0,30}?"
                       r"(三视图|定妆照|空间全景|场景空景|室内全景|外立面|场景基准图|道具基准图)", positive)
    if design and not (target or direct or re.search("视频|剧本|分镜|检查|查看|还缺", positive)):
        view = design[1]
        kind = "role" if view in {"三视图", "定妆照"} else "object" if view == "道具基准图" else "scene"
        options = [c for c in cards if c["kind"] == kind]
        found = mentioned_cards(message, options, include_drafts=True)
        if len(found) != 1:
            return {"notice": f"请在素材库选定一张卡片，再预览{view}。如果未建卡，可先说“收录剧本缺失素材”。"}
        return {"design": {"card_id": found[0]["id"], "view": view},
                "notice": f"已准备「{found[0]['name']}」的{view}方案。候选图需要单独确认生成。"}
    if not (target or direct or "素材画布" in positive):
        return None
    output = "clip" if (target and target[1] != "剧本") or direct else "script"
    # Keep only the creative part for the editor. The original message stays in chat.
    action = re.sub(r"^(?:请|帮我|请帮我)?(?:在|打开|预览|从|用|把|将)?素材(?:库|画布)(?:里|中|上)?的?[，,\s]*", "", message.strip())
    action = re.sub(r"^(?:请|帮我|请帮我)?(?:把|将|用|让|选取|选中|找出|找到)", "", action)
    action = re.sub(r"(?:连到|连接到?|连入|连上)(?:生成|写|创作|直接生成|直接)?(?:剧本|视频|短片)|"
                    r"直接(?:生成|制作|出|做)?(?:\d+秒)?(?:短片|视频)", "", action).strip("，,。！! ")
    result = suggest_links(message, cards)
    seconds = re.search(r"(\d+)秒", positive)
    if output == "clip":
        action = creative_instruction(action)
        if seconds:
            if not 4 <= int(seconds[1]) <= 15:
                return {"notice": "素材画布的独立短片支持 4 至 15 秒，请调整时长或改用多镜头分镜。"}
            result["duration"] = int(seconds[1])
    return {"canvas": {**result, "output": output, "action": action}}


def plan_message(message: str, context: dict, *, use_llm: bool = False) -> dict:
    """Return a validated execution proposal. No media or storage operations."""
    message = message.strip()
    text = _normalize(message)
    history = [str(m.get("content") or "") for m in context.get("history", []) if m.get("role") == "user"]
    previous = [_normalize(m) for m in history]
    completed = set(context.get("completed", []))
    storyboard = context.get("storyboard") or []
    if storyboard:
        completed.add("storyboard")
    duration = int(context.get("duration_seconds") or 15)
    count = int(context.get("scene_count") or len(storyboard) or 3)
    request = context.get("user_request") or (history[0] if history else message)
    plan = {
        "reply": "", "nodes": [], "scene_indexes": [],
        "frame_mode": context.get("frame_mode") or "auto",
        "frame_overrides": dict(context.get("frame_overrides", {})),
        "duration_seconds": duration, "scene_count": count,
        "user_request": request, "voiceover": bool(context.get("voiceover", True)),
        "instruction": message, "changes": [], "reuse_valid": False,
    }

    def explain(reply: str) -> dict:
        return {**plan, "reply": reply}

    creating = re.search(r"(?:写|做|生成|创作|设计|制作).{0,6}(?:剧本|大纲|故事|分镜|打戏|素材绑定)", _NEGATIVE.sub("", text))
    if not creating and re.search(r"(?:查找|查看|列出|检查|还缺|缺少|缺哪些|有哪些|匹配了哪些).{0,10}(?:素材库|素材卡|素材|基准图|三视图)|"
                 r"(?:素材库|素材|基准图|三视图).{0,6}(?:还缺|有哪些|有什么|准备好|齐了吗|有没有|有吗)", text):
        rows = context.get("asset_plan", [])
        available = [c for c in context.get("_cards", []) if c["locked"]]
        found = mentioned_cards(message, available)
        labels = {"missing": "待建卡", "draft": "待确认适用范围", "text": "仅文字或部分缺图",
                  "conflict": "需要选择造型或版本", "ready": "已匹配基准图"}
        lines = ["已核对素材库和入画要素，未调用模型。"]
        if found or not rows:
            items = [f"{c['name']}（{c.get('look') or '默认设定'}，{len(c.get('references', []))} 张图）"
                     for c in found or available]
            lines.append(("找到" if found else "可用素材有") + "、".join(items) if items else "暂无已锁定的素材。")
        if not rows:
            lines.append("完成要素提取后，可按剧本检查缺少的角色、场景和道具。")
        for row in rows:
            shots = "第 " + "、".join(map(str, row["scene_indexes"])) + " 镜" if row["scene_indexes"] else "未分配镜号"
            views = "，建议补充" + "、".join(row["suggested_views"]) if row["suggested_views"] else ""
            lines.append(f"{row['name']} · {shots} · {labels[row['status']]}{views}")
        return explain("\n".join(lines)[:4800])

    if frame_planning.is_continuity_question(text):
        return explain(frame_planning.continuity_report(context))
    if frame_planning.is_limit_request(text):
        return explain(frame_planning.limit_report(context, plan))
    if video_report := video_planning.report(text, context, _scene_indexes(text)):
        return explain(video_report)
    if frame_planning.is_design_question(text):
        return explain(frame_planning.report(context, plan))

    if re.search("复核|复盘|反思|检查项目|有什么问题|需要改进|审查项目", text):
        review = context.get("review") or {}
        warnings = review.get("warnings", [])
        report = "；".join(warnings) if warnings else "当前没有发现明显的旁白或字幕长度问题"
        if use_llm:
            suggestion = _suggest(message, context, DEPS)
            if suggestion.reply:
                report += "。 " + suggestion.reply
        return explain(report + "。" + review.get("advice", "") + "本轮只检查记录，未审阅实际画面。")
    if not text or _QUERY.search(text) or re.search(r"(?:不执行|不要执行|不要运行|禁止生成$|停止生成|不要生成任何|不要生成$)", text):
        done = "、".join(BY_ID[key].label for key in DEPS if key in completed)
        progress = f"已完成{done}。" if done else "尚无已完成步骤。"
        return explain(f"当前项目计划 {duration} 秒、{count} 个镜头。{progress}"
                       "可以指定要修改的镜头，或说“继续”“跑到分镜”“执行全流程”。本轮没有安排执行。")

    positive = _NEGATIVE.sub("", frame_planning.normalize_end_choice(text))
    target_text = re.sub(r"第\d+个?(?:镜头?|分镜)(?:不要动|不动|保持原样|不变|别动)", "", text)
    selected = _scene_indexes(_NEGATIVE.sub("", target_text))
    selected_nodes = []
    if re.search(r"(?:选中|所选|当前|这些|这几|这)(?:的|这个|个)?(?:步骤|节点|环节|这一步|一步|步)|画布选区", positive):
        selected_nodes = context.get("selected_nodes", [])
        if not selected_nodes or any(node not in DEPS for node in selected_nodes):
            return explain("请在画布中选择要调试的步骤。")
        selected = selected or context.get("selected_shots", [])
    if not selected and re.search(r"(选中|所选|当前|这些|这几)(的|这个|个)?(?:镜头|分镜|镜)", positive):
        selected = context.get("selected_shots", [])
        if not selected:
            return explain("请先在画布下方选择一个或多个镜头。")
    if not selected and re.search(r"这一?镜|刚才的镜头|同一镜头|这个镜头|刚才那个|还是它", text):
        selected = context.get("selected_shots", []) or next(
            (ids for old in reversed(previous) if (ids := _scene_indexes(_NEGATIVE.sub("", old)))), [])
        if not selected:
            return explain("请指定镜头编号，例如“只给第 2 镜配音”。")

    if any(i < 1 or i > count for i in selected) and storyboard and "个镜头" not in text:
        return explain(f"镜头编号超出范围，请选择第 1 至 {count} 镜。")
    explicit = extract_explicit(message)
    if not (selected and storyboard and "总时长" not in text):
        duration = explicit.get("duration_seconds", duration)
    if "scene_count" in explicit:
        count = explicit["scene_count"]
    elif not storyboard:
        count = max(min(count, duration), (duration + 59) // 60)
    if not (1 <= count <= 60 and 1 <= duration <= 1800 and count <= duration <= count * 60):
        return explain("请调整总时长或镜头数。项目支持 1 到 1800 秒、1 到 60 镜，每镜 1 到 60 秒。")

    blocked = _restrictions([*context.get("memory", []), *previous, text])
    try:
        plan["video_budget_fen"] = video_planning.budget_in(text)
    except ValueError as exc:
        return explain(str(exc))
    proposal = video_planning.propose(text, positive, context, plan, selected, blocked)
    if proposal:
        return proposal
    current_audio = context.get("audio_mode") or ("narration" if plan["voiceover"] else "source")
    requested_audio = explicit.get("audio_mode")
    if not requested_audio and re.search(r"(?:不需要|不做|不要|不用|无需|关闭|取消|跳过|无)(?:自动)?(?:配音|旁白)", text):
        requested_audio = "source"
    muted = requested_audio in {"source", "music", "silent"}
    if not muted and (not positive.strip("。！!,，") or re.fullmatch("暂时|先|请|本轮|本次", positive)):
        return explain("收到，本轮不执行生成任务。")
    if selected_nodes:
        if set(selected_nodes).intersection(blocked):
            return explain("选中的步骤包含已禁止的生成任务，请先调整选区或明确解除限制。")
        nodes = selected_nodes
        if re.search(r"补齐|补全|上游|依赖|跑到|运行到", positive):
            nodes = _resolve(selected_nodes, completed, blocked)
        names = "、".join(BY_ID[k].label for k in DEPS if k in nodes)
        if not names:
            return explain("当前限制下无法补齐依赖，请检查选中的步骤。")
        if "video_generation" in nodes:
            try:
                plan["video_choice"], plan["video_choices"], selected = video_planning.choices(positive, context, selected)
            except ValueError as exc:
                return explain(str(exc))
        return {**plan, "nodes": nodes, "scene_indexes": selected, "reply": "按照画布选区运行" + names + "。"}
    if _EXPORT.search(positive):
        missing = set(range(1, count + 1)) - set(context.get("local_clips", []))
        if missing or not storyboard:
            detail = "、".join(map(str, sorted(missing)))
            return explain(f"本地导出还缺第 {detail} 镜的有效片段。请先在「镜头素材」导入原片。本次不会生成视频。")
        if selected:
            return explain("本地项目导出会合并全部镜头。如需截取单个镜头，请使用「本地剪辑」。")
        mode = requested_audio or (current_audio if current_audio in {"music", "silent"} else "source")
        label = {"music": "仅保留导入的背景音乐", "silent": "移除音轨", "source": "保留原声",
                 "narration": "用离线配音替换原声"}[mode]
        audio = requested_audio or current_audio
        return {**plan, "nodes": ["quality_check", "voiceover", "subtitles", "timeline",
                                   "video_integration", "asset_management"],
                "reuse_valid": True, "export_mode": mode,
                "export_resolution": video_planning.resolution_in(positive) or "auto",
                "audio_mode": audio, "voiceover": audio == "narration",
                "reply": f"按分镜顺序剪辑 {count} 段现有素材，"
                         + label
                         + "，在本机导出 MP4。不会调用图片或视频生成服务。"}
    fresh = not (history or completed or context.get("outputs") or selected)
    new_brief = ""
    if not (selected and storyboard):
        new_brief = _new_brief(message, allow_bare=fresh)
        plan["user_request"] = new_brief or request
    if not selected:
        if "ratio" in explicit:
            plan["ratio"] = explicit["ratio"]
        if not storyboard or re.search("全片|项目|整体|目标观众|受众|画面风格", text):
            plan.update({k: explicit[k] for k in ("style", "audience") if k in explicit})
    if (duration != plan["duration_seconds"] or count != plan["scene_count"] or request != plan["user_request"]
            or any(plan[k] != context.get(k) for k in ("ratio", "style", "audience") if k in plan)):
        completed.clear()
    if muted:
        if selected:
            return explain("当前静音选项会影响整个项目。要单独静音，请清空对应镜头的旁白文本。")
        plan.update(voiceover=False, audio_mode=requested_audio)
    elif requested_audio == "narration" or re.search(_GOALS["voiceover"], positive):
        plan["voiceover"] = True
        plan["audio_mode"] = "narration"
        plan["local_speech"] = bool(re.search("试听|离线配音|本地配音|合成语音|生成音频|语音合成", positive))
    if plan.get("audio_mode", current_audio) != current_audio:
        completed.difference_update(["voiceover", *DOWNSTREAM["voiceover"]])
    if count != context.get("scene_count", count) or request != plan["user_request"]:
        plan["frame_overrides"] = {}
        plan["video_overrides"] = {}
    mode = frame_planning.frame_choice(positive)
    assigned, project_wide = frame_planning.choices(positive, selected, plan)
    if project_wide:
        selected = []
    if ("尾帧" in positive and "首尾帧" not in positive and "首帧" not in positive
            and re.search(r"(?:补|只做|只生成|单独|仅生成|生成|制作).{0,16}尾帧", positive)):
        if not storyboard or "storyboard" not in completed:
            return explain("只补尾帧需要已有分镜和首帧。请先准备对应镜头的首帧。")
        if "generate_ref_images" in blocked:
            return explain("当前限制不允许生图，本次不补尾帧。")
        frame_planning.apply_choices(plan, assigned, storyboard)
        return {**plan, "scene_indexes": selected, "nodes": ["asset_binding", "generate_ref_images"],
                "reuse_valid": True, "tail_only": True,
                "reply": "沿用已完成的首帧，只补缺少的尾帧。不会重新制作首帧或生成视频。"}
    if frame_planning.settings_only(text, positive):
        if not storyboard or "storyboard" not in completed:
            return explain("请先完成分镜设计，再逐镜调整参考帧。也可以在项目参数中选择参考图模式。")
        frame_planning.apply_choices(plan, assigned, storyboard)
        return {**plan, "scene_indexes": selected, "configure_frames": True,
                "reply": "仅调整参考帧设置，保留分镜原文。本次不会生成图片或视频。"}

    changes = direct_edits(message, selected, storyboard)
    goals = _goals(positive, selected)
    cast = mentioned_cards(positive, context.get("_cards", []))
    casting = not (selected or changes) and bool(
        re.search(r"打戏|交锋|对决|切磋|对打|打斗", positive) or
        (cast and not muted and re.search(r"(?:用|从|根据|让|围绕|查找).*(?:写|拍|创作|设计|制作|生成|做)", positive))
    )
    if casting and not goals:
        goals = ["asset_binding"]
    # A soundtrack-only instruction must not become a new project topic or
    # authorize a model to extend the scope to other parts of the production.
    if muted and (not goals or goals == ["voiceover"]):
        goals = ["voiceover"] if storyboard else ["brief"]
        suggestion = None
    else:
        suggestion = _suggest(message, context, DEPS) if use_llm and not changes else None
    image_count = re.search(r"(\d{1,4})张(?:图|参考图|首帧|关键帧)", positive)
    if image_count and goals == ["generate_ref_images"]:
        requested = int(image_count[1])
        if not 1 <= requested <= count * 2:
            return explain("请指定 1 到每镜两张之间的图片数量。")
        if requested % 2 or selected and len(selected) == requested or mode == FIRST:
            choice = FIRST
        else:
            choice = PAIR
        batch = requested // (2 if choice == PAIR else 1)
        if batch > count or selected and len(selected) != batch:
            return explain("图片数量与指定镜头不匹配。请明确每镜只做首帧，还是做首尾帧。")
        selected = selected or list(range(1, batch + 1))
        assigned = dict.fromkeys(selected, choice)
    frame_planning.apply_choices(plan, assigned, storyboard)
    if suggestion and selected and storyboard and suggestion.changes:
        changes = [c for c in suggestion.changes if c.scene_index in selected]
        if not changes:
            return explain("建议的修改超出指定镜头，未应用。")
    if changes:
        targets = edit_goals(changes, message, blocked)
        if any(c.scene_index not in selected for c in changes):
            return explain("修改超出指定镜头，未应用。")
        if any(c.field not in {"dialogue_or_voiceover", "caption", "sfx"} for c in changes) and re.search(
            r"不改画面|画面不变|画面别动|画面不动|保持画面", text
        ):
            return explain("这次改动会影响画面，已保留原稿。")
        if any(c.field in {"dialogue_or_voiceover", "sfx"} for c in changes):
            completed.discard("voiceover")
        # Preserve visual and audio versions outside the requested shots.
        selected_names = "、".join(map(str, selected))
        planned = _resolve(targets, completed, blocked)
        return {**plan, "scene_indexes": selected, "changes": [c.model_dump() for c in changes],
                "nodes": planned, "user_request": request, "voiceover": context.get("voiceover", True),
                "audio_mode": current_audio,
                "reply": f"修改第 {selected_names} 镜的 {len(changes)} 处内容，保留其他镜头。" +
                         ("随后执行" + "、".join(BY_ID[k].label for k in planned) + "。" if planned else "本次只保存修改。")}
    if selected and context.get("valid") and storyboard and "storyboard" in completed:
        # A partial result can fully cover the requested subset.
        completed.update(k for k, ids in context["valid"].items() if set(selected).issubset(ids))
    if casting and goals and goals[0] in {"brief", "outline_gen", "story_gen", "storyboard", "asset_binding"}:
        # A new scene with a named cast must not reuse the old outline of an unrelated story.
        completed.clear()
        plan["user_request"] = creative_instruction(message) or request
    if fresh and new_brief and not goals and not (suggestion and suggestion.nodes) and not blocked:
        goals = ["storyboard"]
    if _CONTINUE.fullmatch(text):
        goals = [node for node in DEPS if node not in completed][:1]
        if not goals:
            return explain("当前流程已全部完成。可以指定镜头和步骤进行修改。")
    elif not goals and suggestion:
        goals = suggestion.nodes
        selected = selected or suggestion.scene_indexes
        if not goals:
            return explain(suggestion.reply or "请补充要处理的步骤。")
    elif not goals and not context.get("user_request") and not blocked and positive:
        goals = ["storyboard"]
    if any(node not in DEPS for node in goals):
        return explain("计划中包含不可用工具，请指定画布上的步骤。")
    if any(i < 1 or i > count for i in selected):
        return explain(f"镜头编号超出范围，请选择第 1 至 {count} 镜。")
    if not goals:
        return explain("没有安排生成任务。可指定目标步骤或镜头编号。")

    if blocked and goals[0] in ("asset_management", "video_integration") and "video_generation" not in completed:
        goals = ["asset_binding" if "generate_ref_images" in blocked else "generate_ref_images"]
        if goals[0] in completed:
            return explain("已到允许的生成范围，将保留现有结果。")
    if any(k in {"asset_management", "video_integration", "timeline"} for k in goals) or _CONTINUE.fullmatch(text):
        plan["reuse_valid"] = not re.search("重做|重新|重跑|从头|全部重来", text)
    if "generate_ref_images" in goals and re.search("只补|补齐|补全|缺失的|缺少的|跳过已有|没生成的", positive):
        plan["reuse_valid"] = True
    if re.search(r"从头(?:到尾|重做|重跑|执行|开始)|重跑全流程|全流程重跑|全部重来|重新执行全流程", positive):
        completed.clear()
        plan["reuse_valid"] = False
    # Let the harness compare the requested profiles before reusing a cached
    # final mix. Leave the saved shot design and its inputs in place.
    check_profiles = (plan["reuse_valid"] and "video_generation" not in blocked
                      and video_planning.requests_spec(positive)
                      and any(g in DOWNSTREAM["video_generation"] for g in goals))
    if check_profiles:
        completed.difference_update({"video_generation", *DOWNSTREAM["video_generation"]})
    nodes = _resolve(goals, completed, blocked)
    if not nodes:
        return explain("该步骤受当前生成限制约束，已暂停执行。")
    if plan["reuse_valid"] and set(nodes) <= completed:
        return explain("这些步骤已有有效结果。需要重新制作时请说“重新执行”并指定步骤。")
    if "video_generation" in nodes:
        try:
            plan["video_choice"], plan["video_choices"], selected = video_planning.choices(positive, context, selected)
        except ValueError as exc:
            return explain(str(exc))
    scope = "第 " + "、".join(map(str, sorted(set(selected)))) + " 镜" if selected else "全片"
    names = "、".join(BY_ID[node].label for node in goals)
    reply = f"按 {duration} 秒、{count} 个镜头规划。本轮{scope}的目标是{names}，安排 {len(nodes)} 个步骤。"
    if "brief" in nodes:
        matches = mentioned_cards("，".join((plan["user_request"], context.get("requirements") or "", positive)),
                                  context.get("_cards", []))
        if matches:
            reply += "素材库中找到" + "、".join(c["name"] for c in matches)[:800] + "。按入画要素匹配，缺少的设定列入剧本清单。"
    if muted:
        reply += {"music": "仅用背景音乐，不生成旁白。" + ("" if context.get("music_key") else "请在镜头素材中导入音乐。"),
                  "silent": "成片静音，不生成旁白。", "source": "保留原声，不生成旁白。"}[requested_audio]
    if "video_generation" in blocked:
        reply += "本轮不生成视频。"
    if "generate_ref_images" in blocked:
        reply += "本轮不生成图片。"
    return {
        **plan, "reply": reply, "nodes": nodes, "scene_indexes": sorted(set(selected)),
        "duration_seconds": duration, "scene_count": count,
    }
