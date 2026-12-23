"""Conversation planner for the video studio. Only the executor may run tools."""
from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from agents.revisions import direct_edits, edit_goals
from agents import footage_review, frame_planning, video_planning
from agents.auto_brief import extract_explicit
from agents.creative_intent import creative_instruction, creative_topic
from agents.project_review import director_read, memory_bans
from agents.shot_scope import normalize as _normalize, scene_indexes as _scene_indexes, scoped_memory
from agents.step_scope import numbered_steps, resume_step_ids
from graphs.studio import BY_ID, DEPS, DOWNSTREAM, ShotChange
from services.asset_matching import mentioned_cards, suggest_links
from services.shot_design import FIRST, PAIR, element_catalog


class Suggestion(BaseModel):
    nodes: list[str] = Field(default_factory=list, max_length=32)
    inspect: list[Literal["outline_gen", "story_gen", "storyboard", "recent_runs", "review", "asset_library",
                          "director_task", "media_status"]] = Field(default_factory=list, max_length=8)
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
    "voiceover": r"配音|旁白|重配|配声|配上声音|配个音|画外音|试听|语音|生成音频|(?i:wav)",
    "subtitles": r"字幕",
    "timeline": r"时间线|剪辑|混音",
    "video_integration": r"合成(?!语音|旁白|音频|配音)|整合|导出(?!语音|旁白|配音|音频|[Ww][Aa][Vv])|成片|剪辑清单",
    "asset_management": r"归档|入库|全流程|完整流程|全部流程|全部跑完|自动完成|自动制作|完整视频|从头到尾|一键完成|一键成片|自动成片",
}
_NEGATIVE = re.compile(r"(?:不再|不要|不能|不许|不需要|禁止|暂停|取消|别|暂不|不做|不生成|不生|不出(?!镜|现|场)|不改|不动|不用|跳过|无需|避免|不(?=重拍|补拍|导出|输出|合成|交付|人工审片|试听|确认旁白))[^，,。；;\n]*")
_QUERY = re.compile(r"总结|汇总|进度|做到了哪|做到哪|哪些步骤|有什么功能|怎么用|如何|为什么|只讨论|仅分析|先分析|只规划")
_CONTINUE = re.compile(
    r"^(?:请帮我|请|帮我)?(?:(?:继续|接着|恢复)(?:执行|运行|完成|做)?(?:下1步|"
    r"(?P<prior>(?:原来?|上次|刚才|剩余|剩下|未完成|未执行|之前|当前|暂停|中断)的?"
    r"(?:导演)?(?:工作|任务|步骤|流程|计划|执行)))?|下1步|往下跑)[。！!，,]*$"
)
_EXPORT = re.compile(r"(?:导出|合成|剪辑|拼接).*?(?:mp4|本地|现有|已有|导入|上传|原片)|"
                     r"(?:交付|输出|做成|生成|制作|给我)(?:一[个条份段])?(?:本地)?(?:480p|720p|1080p|4k)?mp4|"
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
        for key, resource in (("generate_ref_images", r"图|帧"), ("video_generation", r"视频|成片|短片|影片|重拍|补拍")):
            positive = _NEGATIVE.sub("", text)
            if ((re.search(_GOALS[key], positive) and not frame_planning.settings_only(text, positive))
                    or re.search(r"(?:允许|恢复|开启|现在可以).{0,6}(?:" + resource + ")", positive)):
                blocked.discard(key)
            if any(re.search(resource, m.group()) for m in _NEGATIVE.finditer(text)):
                blocked.add(key)
    return blocked


def _memory(context, ids):
    return scoped_memory(context.get("memory", []), context.get("memory_context", {}), ids)


def task_constraints(message, context, ids=()):
    texts = [*(m["content"] for m in context.get("history", []) if m["role"] == "user"), message]
    blocked = _restrictions([_normalize(t) for t in texts])
    for note in _memory(context, ids):
        blocked.update(memory_bans(note))
    return sorted(blocked)


def needs_frame_review(message: str) -> bool:
    positive = _NEGATIVE.sub("", _normalize(message))
    frames = r"(?:参考图|参考帧|首尾帧|首帧|尾帧)"
    return bool(re.search(rf"(?:确认|审阅|审核|复核|验收|先(?:让我|给我)?看)(?:每镜|逐镜|全部|一下)?{frames}|"
                          rf"{frames}(?:先|需|需要|等我|由我|人工|逐镜|我)*(?:通过|确认|审阅|审核|复核|验收)", positive))


def resume_command(message: str) -> bool:
    """Only unconditional continuations can reuse the current checkpoint."""
    return bool(_CONTINUE.fullmatch(_normalize(message)))


def resume_through(message: str) -> str | None:
    """Recognize an exact checkpoint command plus one stop, never arbitrary modifiers."""
    text = _normalize(message).strip("。！!，,")
    if re.fullmatch(r"(?:请|帮我|请帮我)?(?:单步继续|下1步|(?:继续|接着|恢复|只跑)(?:执行|运行|完成|做)?下1步)", text):
        return "next"
    match = re.fullmatch(
        r"(.+?)[，,；;]?(?:(?:只|先|仅)(?:执行|运行|跑|走)(?:下)?1步|"
        r"(?:执行到|运行到|跑到|到|在)第?(\d{1,3})步(?:后|之后)?(?:暂停|停下|停一下)?)", text)
    if not match or not _CONTINUE.fullmatch(match[1]):
        return None
    if not match[2]:
        return "next"
    number = int(match[2])
    if not 1 <= number <= len(DEPS):
        raise ValueError(f"画布步骤范围是 01–{len(DEPS)}，请核对断点编号")
    return list(DEPS)[number - 1]


_RESUME_SHOTS = r"(?:第\d{1,3}(?:(?:、|,|，|和|及|到|至|[-~])第?\d{1,3})*(?:个)?(?:镜头?|分镜)|(?:选中|所选)的?(?:镜头?|分镜))"
_RESUME_PREFIX = (r"(?:请帮我|请|帮我)?(?:先|只|仅)?(?:继续|接着|恢复)(?:执行|运行|完成|做)?"
                  r"(?:(?:原|上次|剩余|未完成)的?(?:任务|步骤|流程|执行))?[，,；;]?"
                  r"(?:先|只|仅)?(?:处理|执行|跑|做)?")


def resume_steps(message: str, selected: list[int], nodes: list[str]) -> dict | None:
    """Resume a branch of the checkpoint. Numbered steps never imply a new plan."""
    text = _normalize(message).strip("。！!，,")
    match = re.fullmatch(_RESUME_PREFIX + rf"(?:({_RESUME_SHOTS})(?:的|和|，|,)?(?:只跑|只做|只执行)?)?(.+)", text)
    if not match:
        return None
    shots, group = match.groups()
    if re.fullmatch(r"(?:选中|所选)的?(?:画布)?(?:步骤|节点|环节)", group) or (shots and group in {"步骤", "节点"}):
        if not nodes:
            raise ValueError("请先在画布上选择待继续的步骤")
        keys = nodes
    else:
        keys = resume_step_ids(group)
        if not keys:
            return None
    ids = None
    if shots:
        ids = _scene_indexes(shots) if shots.startswith("第") else selected
        if not ids:
            raise ValueError("请在分镜条选中要继续的镜头，或直接指定镜号")
    return dict(nodes=keys, scene_indexes=ids)


def resume_shots(message: str, selected: list[int]) -> tuple[list[int], str] | None:
    """A shot batch is a filter on an existing checkpoint, never a new creative brief."""
    text = _normalize(message).strip("。！!，,")
    command = re.fullmatch(
        _RESUME_PREFIX + rf"({_RESUME_SHOTS})(?:的?剩余步骤)?"
        r"(?:[，,；;]?((?:执行到|运行到|跑到|到|在)第?\d{1,3}步(?:后|之后)?(?:暂停|停下|停一下)?|只跑下1步))?", text)
    if not command:
        return None
    ids = _scene_indexes(command[1]) if command[1].startswith("第") else selected
    if not ids:
        raise ValueError("请先在分镜条选中要继续的镜头，或直接指定镜号")
    through = resume_through("继续，" + command[2]) if command[2] else ""
    return ids, through


def retry_command(message: str) -> bool:
    return bool(re.fullmatch(r"(?:请|帮我|请帮我)?(?:仅|只)?(?:重试|重跑|重新执行|重新运行)"
                             r"(?:刚才|上次)?失败的?(?:步骤|镜头|节点|部分|任务)[。！!]*", _normalize(message)))


def round_request(message: str) -> int | None:
    """Inspect a director round. Never interpret its number as a shot or step."""
    match = re.fullmatch(
        r"(?:请帮我|帮我|请)?(?:查看|打开|看看|回顾|复盘|检查)?(?:导演任务的?)?"
        r"第([0-9零一二两三四五六七八九十]{1,5})轮的?(?:计划|任务|执行记录|分工|调试记录|执行情况|做了什么)[。！!？?]*",
        _normalize(message))
    if not match:
        return None
    number = _normalize(match[1])
    if not number.isdecimal():
        raise ValueError("请用数字指定要查看的轮次")
    return int(number)


def file_check_command(message: str) -> bool:
    """A local read-only request. Do not consume a creative brief or a repair command."""
    return bool(re.fullmatch(
        r"(?:请帮我|请|帮我)?(?:先|只)?(?:检查|校验|核对|扫描|排查)(?:一下|下)?"
        r"(?:当前|这个|本)?(?:工程|项目|素材|媒体)的?(?:媒体|素材)?文件(?:完整性|是否完整|是否缺失)?[。！!？?]*",
        _normalize(message)))


def _suggest(message: str, context: dict, tools: dict, ids=()) -> Suggestion:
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
    project["memory"] = _memory(context, ids)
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
    # "自动完成第 2 镜配音" is an audio task. The word "自动" does not
    # authorize the rest of the project or an export of the film.
    focus = re.sub(r"自动(?:完成|制作)(?=(?:第[\d、至到和]+个?(?:镜头?|分镜)的?)?(?:配音|旁白|语音|字幕|试听))", "", focus)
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


def _wants_audio_file(positive: str) -> bool:
    """Keep direction and copy edits separate from an actual offline audition."""
    if re.search(r"只(?:写|改|要|生成|准备)(?:旁白|台词|配音)?(?:文案|文本|文字|稿)|仅文本|配音(?:文案|稿|文本|要求|方案)", positive):
        return False
    return bool(re.search(r"试听|离线配音|本地配音|自动配音|重新配音|重配|配个音|"
                          r"(?:镜头?|分镜|仅|只)配音|合成.{0,12}(?:语音|音频|旁白|配音)|生成.{0,12}(?:音频|语音)|语音合成|"
                          r"(?:给|为|完成).{0,18}配音(?!稿|文案|文本|要求|方案)|wav", positive, re.I))


def _audio_only(positive: str) -> bool:
    return bool(re.search(_GOALS["voiceover"], positive) and not re.search(
        r"mp4|成片|影片|剪辑|时间线|全流程|完整流程|归档|视频|参考图|首帧|尾帧|生图|"
        r"创作|剧本|大纲|故事|镜头设计|做分镜|设计分镜|制作分镜|生成分镜|自动完成整片", positive, re.I))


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

    def observation(reply: str) -> dict:
        # Only local, read-only questions may keep an existing one-shot grant.
        # A second instruction or a new restriction must always expire it.
        return {**explain(reply), "observation": not re.search(
            r"[，,。；;！？!?].+|取消|停用|(?<!为什么)停止|关闭|撤销|修改|更改|(?<!为什么)暂停|先别|不要|不再|禁止|别再|暂不|先不", text)}

    if footage_review.CHECK.fullmatch(text):
        report = director_read("media_status", context).get("repetition")
        return observation(footage_review.describe(report) if report else "请先导入原片或采用候选短片。")
    if re.fullmatch(r"(?:请|帮我)?(?:只|仅)?(?:重新检查|复检|重新质检)(?:本次|当前|所有)?"
                    r"(?:文件异常|文件检查失败|解码失败|质检失败)(?:的)?(?:镜头|片段|原片)?[。！!]*", text):
        media = director_read("media_status", context)
        ids = sorted(set(media.get("failed", [])) & set(media.get("local_clips", [])))
        if not ids:
            return explain("当前剪辑中没有可复检的异常原片。缺失的文件请先重新导入或换片。")
        return {**plan, "nodes": ["quality_check"], "scene_indexes": ids, "local_video_plan": True,
                "reply": "仅复检第 " + "、".join(map(str, ids)) + " 镜现有文件，保留其他镜头、原片和声音。不生成媒体。"}

    if re.search(r"(?:导演)?任务(?:进度|状态|怎么样|到哪)|(?:查看|检查|当前|本轮|这次)(?:的)?(?:导演)?任务(?:[？?。]|$)|"
                 r"为什么(?:停|暂停|没继续)|还在等什么|任务卡在|自动交付(?:状态|开启了吗|开了吗|进度)", text):
        task = director_read("director_task", context)
        if not task:
            return explain("当前没有导演任务。可以指定交付目标，或在画布预览中选择导演跟进验收。")
        rest = "、".join(BY_ID[k].label for k in task["pending"])
        passed = sum(r["passed"] for r in task["checks"])
        return observation(f"本轮目标为{task['label']}。{task['detail']}。已执行 {task['replans']} 轮局部修正。" +
                           (f"通过 {passed}/{len(task['checks'])} 项验收。" if task["checks"] else "") +
                           ("待执行" + rest + "。" if rest else ""))
    if re.search(r"(?:还缺|缺少|缺哪些|哪些镜头缺|哪些镜头还缺).{0,5}(?:原片|片段|视频)|"
                 r"审片(?:进度|情况|结果)|(?:哪些|还有哪些).{0,6}(?:退回|待审|重审|定版)|交付缺口", text):
        media = director_read("media_status", context)
        if media:
            lines = [f"当前交付范围为 {media['cuts']} 段，素材画布有 {media['candidates']} 段候选短片。"]
            for key, label in (("missing", "缺原片"), ("failed", "文件检查失败"), ("rejected", "退回"),
                               ("approved", "人工审片通过"), ("outdated_reviews", "剪辑变更待重审"),
                               ("stale_references", "剪辑仍引用旧版"),
                               ("missing_speech", "试听文件异常"),
                               ("narration_approved", "旁白定版"), ("narration_pending", "待定版旁白")):
                shots = "、".join(map(str, media.get(key, [])))
                lines.append(f"{label} · 第 {shots} 镜" if shots else f"{label} · 无")
            if media.get("stale_references"):
                lines.append("可说“同步剪辑引用”，核对换片后的每段入点。")
            if overruns := media.get("voice_overruns"):
                lines.append("第 " + "、".join(map(str, overruns)) + " 镜的定版旁白超出片段时长，可说“按定版旁白调整剪辑”。")
            if media.get("music_issue"):
                lines.append(media["music_issue"])
            if suggestions := media.get("suggestions"):
                lines.append("已有可选短片 · " + "、".join(f"第 {i} 镜 {n} 段" for i, n in suggestions.items()))
                lines.append(f"可说“给第 {next(iter(suggestions))} 镜推荐候选短片”。采用前仍需核对实际画面。")
            return observation("\n".join(lines))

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
    frame_gate = (needs_frame_review(message) and not re.search(r"[?？]|是否|能否|吗", text)
                  and re.search(r"(?:再|之后|通过后|确认后).*(?:生成视频|视频生成|视频片段|自动完成|全流程)", _NEGATIVE.sub("", text)))
    if frame_planning.is_design_question(text) and not frame_gate:
        return explain(frame_planning.report(context, plan))

    continuation = _CONTINUE.fullmatch(text)
    if continuation and continuation["prior"]:
        # The HTTP handler already returned the active checkpoint, if one exists.
        return explain("当前没有可继续的任务。可查看项目历史，或指定下一步要调试的环节。")
    if re.search("复核|复盘|反思|检查项目|有什么问题|需要改进|审查项目", text) and not frame_gate:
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
    numbered = None if continuation else numbered_steps(text, set(task_constraints(message, context, selected)))
    if numbered is not None:
        if not numbered["nodes"]:
            return explain(numbered["reply"])
        if any(not 1 <= i <= count for i in selected):
            return explain(f"镜头编号超出范围，请选择第 1 至 {count} 镜。")
        if (re.search(r"改成|改为|替换为|设为(?!第?\d+步)|主题是|(?:导出|交付|输出).*mp4|付费|预算", text, re.I)
                or selected_nodes):
            return explain("按编号调试沿用当前项目。请单独提交内容修改、导出或画布选区指令，本轮未执行。")
        return {**plan, **numbered, "scene_indexes": sorted(set(selected))}
    explicit = extract_explicit(message)
    if not (selected and storyboard and "总时长" not in text):
        duration = explicit.get("duration_seconds", duration)
    if "scene_count" in explicit:
        count = explicit["scene_count"]
    elif not storyboard:
        count = max(min(count, duration), (duration + 59) // 60)
    if not (1 <= count <= 60 and 1 <= duration <= 1800 and count <= duration <= count * 60):
        return explain("请调整总时长或镜头数。项目支持 1 到 1800 秒、1 到 60 镜，每镜 1 到 60 秒。")

    blocked = set(task_constraints(message, context, selected))
    changes = direct_edits(message, selected, storyboard)
    if (changes and all(c.field in {"dialogue_or_voiceover", "caption", "sfx"} for c in changes)
            and not edit_goals(changes, text, blocked)):
        # “先不配音” on a line edit is a save-only instruction. In particular it
        # does not switch the whole production to source audio or mute it.
        return {**plan, "scene_indexes": selected, "changes": [c.model_dump() for c in changes],
                "reply": "只保存第 " + "、".join(map(str, selected)) + " 镜的文字修改，保留全片声音模式，不执行制作步骤。"}
    try:
        plan["video_budget_fen"] = video_planning.budget_in(text)
    except ValueError as exc:
        return explain(str(exc))
    audio_only = _audio_only(positive)
    exporting = not audio_only and _EXPORT.search(positive) and "剪辑清单" not in positive
    proposal = None if exporting else video_planning.propose(text, positive, context, plan, selected, blocked)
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
    fresh = not (history or completed or context.get("outputs") or selected)
    if exporting:
        if selected:
            return explain("本地项目导出会合并全部镜头。如需截取单个镜头，请使用「本地剪辑」。")
        voice_review = bool(re.search(r"试听|(?:确认|定版|验收)(?:每镜|逐镜|全部)?(?:配音|旁白)|"
                                      r"(?:配音|旁白)(?:逐镜|先|需|需要|等我|人工|由我)*(?:定版|确认|验收)", positive))
        if context.get("autonomous") is False and (voice_review or "人工审片" in positive):
            return explain("确认后再导出需要导演任务跟进。请启用导演跟进验收，或先单独完成审阅。")
        if voice_review:
            if muted or (context.get("mix") and not context["mix"]["narration"]):
                return explain("旁白定版与本次声音或混音设置冲突。请先在剪辑台开启旁白，或改为无旁白交付。")
            requested_audio = "narration"
        # One turn can both introduce the subject and ask for a local deliverable.
        # An export of existing work must never silently discard its source shots.
        new_brief = _new_brief(message, allow_bare=fresh)
        prepared = bool(completed or context.get("outputs"))
        if prepared and (duration != plan["duration_seconds"] or count != plan["scene_count"]
                         or ("ratio" in explicit and explicit["ratio"] != context.get("ratio"))
                         or (new_brief and creative_topic(new_brief) != creative_topic(request))):
            return explain("导出要求与已有项目的主题、时长、镜头数或画幅不一致。请先调整项目参数和分镜，或按现有项目导出。原有素材已保留。")
        if not prepared:
            plan.update(user_request=new_brief or request, duration_seconds=duration, scene_count=count)
            plan.update({k: explicit[k] for k in ("ratio", "style", "audience") if k in explicit})
            if count != context.get("scene_count", count) or plan["user_request"] != request:
                plan.update(frame_overrides={}, video_overrides={})
        media = context.get("media_status") or {}
        shots = media.get("scenes") if prepared else None
        missing = set(shots or range(1, count + 1)) - set(context.get("local_clips", []))
        follow = context.get("autonomous") is not False and (
            context.get("autonomous") or new_brief or voice_review or "人工审片" in positive
            or re.search(r"自动|自主|接管|交付|禁止.*视频|不生成视频|不重拍|不补拍", text))
        if (missing or not storyboard) and not follow:
            detail = "、".join(map(str, sorted(missing)))
            return explain(f"本地导出还缺第 {detail} 镜的有效片段。请先在「镜头素材」导入原片。本次不会生成视频。")
        mode = requested_audio or (current_audio if current_audio in {"music", "silent"} else "source")
        if not requested_audio and current_audio == "narration":
            mix = context.get("mix")
            if (mix and mix["narration"]) or (not mix and (context.get("voice_approvals") or media.get("recorded"))):
                mode = "narration"
        label = {"music": "仅保留导入的背景音乐", "silent": "移除音轨", "source": "保留原声",
                 "narration": "用离线配音替换原声"}[mode]
        if context.get("mix"):
            label = "使用已保存的混音决定"
        elif mode == "narration" and media.get("recorded"):
            label = "使用定版的试听音轨与其他镜头的旁白"
        audio = requested_audio or current_audio
        preparation = _resolve(["storyboard"], completed, blocked) if not storyboard else []
        arrangement = "按已保存的剪辑决定" if context.get("has_edit") else "按分镜顺序"
        cuts = media.get("cuts", count) if prepared else count
        return {**plan, "nodes": [*preparation, "quality_check", "voiceover", "subtitles", "timeline",
                                   "video_integration", "asset_management"],
                "reuse_valid": True, "export_mode": mode,
                "require_review": "人工审片" in positive,
                "require_voice_review": voice_review, "local_speech": voice_review,
                "export_resolution": video_planning.resolution_in(re.sub("mp4", " ", positive, flags=re.I)) or "auto",
                "audio_mode": audio, "voiceover": audio == "narration",
                "reply": (f"按 {duration} 秒、{count} 个镜头准备分镜。" if not storyboard else "") +
                         ("先完成可独立执行的步骤，等待补齐原片后再继续。" if missing else "") +
                         ("先用本机语音包制作试听，等有台词的镜头逐一确认定版。" if voice_review else "") +
                         arrangement + f"剪辑 {cuts} 段素材，"
                         + label
                         + "，在本机导出 MP4。不会调用图片或视频生成服务。"}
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
        if selected and current_audio != "narration" and storyboard:
            return explain("当前项目没有开启旁白。请先在项目参数中切换到旁白配音，再指定镜头试听。已保留全片声音设置。")
        plan["voiceover"] = True
        plan["audio_mode"] = "narration"
        plan["local_speech"] = _wants_audio_file(positive)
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

    goals = _goals(positive, selected)
    if audio_only and not muted and (plan.get("local_speech") or re.search("配音文案|旁白文案|配音稿", positive)):
        goals = ["subtitles" if "字幕" in positive else "voiceover"]
    if "剪辑清单" in positive:
        goals = ["video_integration"]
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
        suggestion = _suggest(message, context, DEPS, selected) if use_llm and not changes else None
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
        targets = edit_goals(changes, text, blocked)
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
    if plan.get("local_speech") and "subtitles" in goals:
        completed.discard("voiceover")
    if casting and goals and goals[0] in {"brief", "outline_gen", "story_gen", "storyboard", "asset_binding"}:
        # A new scene with a named cast must not reuse the old outline of an unrelated story.
        completed.clear()
        plan["user_request"] = creative_instruction(message) or request
    if fresh and new_brief and not goals and not (suggestion and suggestion.nodes) and not blocked:
        goals = ["storyboard"]
    if continuation:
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

    waiting_for_film = (context.get("director_task") or {}).get("status") in {"paused", "waiting_input"}
    if ("剪辑清单" in positive and not selected and context.get("autonomous") is not False and
            (blocked or waiting_for_film or re.search("不补拍|仅用现有|只用已有|缺片|留空", text))):
        preparation = _resolve(["storyboard"], completed, blocked) if "storyboard" not in completed else []
        return {**plan, "nodes": [*preparation, "quality_check", "voiceover", "subtitles", "timeline",
                                   "video_integration"],
                "allow_gaps": True, "reuse_valid": True, "duration_seconds": duration, "scene_count": count,
                "reply": "按现有片段和分镜编排剪辑清单。缺片位置保留时长并标明镜号，不补图、不补拍、不导出 MP4。"}
    if blocked and goals[0] in ("asset_management", "video_integration") and "video_generation" not in completed:
        goals = ["asset_binding" if "generate_ref_images" in blocked else "generate_ref_images"]
        if goals[0] in completed:
            return explain("已到允许的生成范围，将保留现有结果。")
    if any(k in {"asset_management", "video_integration", "timeline"} for k in goals) or continuation:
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
    if "voiceover" in nodes and plan.get("local_speech"):
        reply += "使用本机离线语音生成 WAV，可在镜头素材中试听和定版。"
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
