"""One assignment, one tool, and a bounded review loop for each specialist."""
from __future__ import annotations

from copy import deepcopy
import re
from time import perf_counter
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from agents.creative import critique
from agents.shot_scope import scoped_memory
from graphs.state import KeyElement, StoryboardScene
from graphs.studio import BY_ID, DEPS, Plan
from services.llm_types import LLMStructuredParseError
from services.project_media import SPEECH_RATE, voice_capacities
from services.studio_assets import identity_key
from services.shot_design import PAIR, chosen_elements, element_catalog
from services.studio_models import text_profile
from tools.production import TOOLS, Task


# Some tools also consume earlier artifacts beyond their immediate scheduling dependencies.
_EXTRA = {
    "story_gen": ("brief",),
    "key_elements": ("brief",),
    "storyboard": ("brief", "story_gen", "storyboard"),
    "asset_binding": ("key_elements", "brief"),
    "generate_ref_images": ("storyboard", "key_elements"),
    "video_generation": ("storyboard",),
    "quality_check": ("storyboard",),
    "subtitles": ("storyboard",),
    "timeline": ("video_generation", "voiceover"),
    "asset_management": ("storyboard", "asset_binding"),
}
# The element extractor cannot accept feedback, so invoking it again would repeat the same request.
_REPAIRABLE = {"brief", "outline_gen", "story_gen", "storyboard"}
_SCHEMAS = {"storyboard": TypeAdapter(list[StoryboardScene]), "key_elements": TypeAdapter(list[KeyElement])}


def _neighbors(shots, ids):
    """Share only the frame facing the edit. Captions and dialogue stay out of scope."""
    neighbors = []
    for shot in shots:
        i = shot["scene_index"]
        if i in ids or (i - 1 not in ids and i + 1 not in ids):
            continue
        row = {"scene_index": i, "element_ids": shot.get("element_ids")}
        if i + 1 in ids:
            row["last_frame_intent"] = shot.get("last_frame_intent", "")[:400]
        if i - 1 in ids:
            row["first_frame_intent"] = shot.get("first_frame_intent", "")[:400]
        neighbors.append(row)
    return neighbors


def tool_context(key, inputs, ids):
    selected = {}
    for source in (*DEPS[key], *_EXTRA.get(key, ())):
        if source not in inputs:
            continue
        value = inputs[source]
        if ids != [0] and BY_ID[source].scope == "scene":
            if key == "subtitles" and source == "storyboard":
                # Earlier shots determine the offset but their scripts are private.
                value = [row if row["scene_index"] in ids else
                         {"scene_index": row["scene_index"], "duration": row["duration"]} for row in value]
            else:
                if key == source == "storyboard":
                    selected["_neighbors"] = _neighbors(value, ids)
                value = [row for row in value if row["scene_index"] in ids]
        selected[source] = value
    if key in ("video_integration", "generate_ref_images", "video_generation", "voiceover", "quality_check") and "_project" in inputs:
        selected["_project"] = inputs["_project"]
    if key in {"timeline", "video_integration"}:
        selected["_edit"] = inputs.get("_edit")
    if key == "quality_check" and inputs.get("_edit"):
        selected["_cuts"] = [{k: cut[k] for k in ("scene_index", "version_id", "clip_in", "duration")}
                             for cut in inputs["_edit"]["cuts"] if cut["scene_index"] in ids]
    if key == "voiceover" and (inputs.get("_delivery_voice") or inputs.get("_edit")):
        capacities = voice_capacities((inputs.get("_edit") or {}).get("cuts", []))
        # Independent auditions may outlast a trim so the editor can fit the
        # cut to a line. Delivery tasks enforce the shortest actual occurrence.
        limits = {s["scene_index"]: capacities[s["scene_index"]] for s in selected.get("storyboard", [])
                  if s["scene_index"] in capacities and (inputs.get("_delivery_voice")
                  or capacities[s["scene_index"]] > s["duration"] * SPEECH_RATE)}
        if limits or inputs.get("_delivery_voice"):
            selected["_voice_limits"] = limits
        if inputs.get("_selected_voice"):
            selected["_selected_voice"] = True
    if key == "timeline":
        selected["_voices"] = inputs.get("_voices", {})
        if inputs.get("_manifest_gaps"):
            selected["_manifest_gaps"] = inputs["_manifest_gaps"]
    if key in {"generate_ref_images", "video_generation"}:
        frames = inputs.get("_frames", {})
        selected["_frames"] = {i: frames.get(i, frames.get(str(i))) for i in ids if i in frames or str(i) in frames}
    if key == "video_generation" and "_videos" in inputs:
        selected["_videos"] = {row["scene_index"]: row for row in inputs["_videos"] if row["scene_index"] in ids}
    if key in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard", "generate_ref_images", "video_generation"}:
        selected["_memory"] = scoped_memory(inputs.get("_memory", []), inputs.get("_memory_context", {}), ids)
    if key in {"brief", "asset_binding", "storyboard", "outline_gen", "story_gen", "key_elements"}:
        selected["_assets"] = [a for a in inputs.get("_assets", []) if a["locked"] and (
            ids == [0] or not a["scene_indexes"] or set(ids).intersection(a["scene_indexes"]))]
    return deepcopy(selected)


class _Rejected(ValueError):
    """A content defect, distinct from a tool or provider failure."""


def _review_writing(key, result, task):
    if key == "brief":
        text = "\n".join(result.get(k, "") for k in ("concept", "hook", "visual_style", "ending"))
    else:
        text = result
        if not isinstance(text, str) or not text.strip():
            raise _Rejected("需要非空的完整文本")
        def compact(value):
            return re.sub(r"[\s。！？.!,，、：:《》]+", "", value)

        body = compact(text)
        if not body or body == compact(task.settings.user_request):
            raise _Rejected("不能只复述题目，请写出具体的场景、动作变化和结尾")
        if key == "story_gen" and body == compact(task.inputs.get("outline_gen", "")):
            raise _Rejected("剧本与大纲相同，请用连续的动作和环境变化扩写为可拍摄的正文")
        if re.search(r"(?m)^\s*(?:\*\*)?(?:分镜|镜头)\s*[一二三四五六七八九十0-9]+\s*[:：.、]", text):
            raise _Rejected("不要提前拆成分镜列表，请按照本步骤的要求撰写正文")
    if task.framing.conflicts(text):
        raise _Rejected("画面构图与要求冲突，请全篇遵守" + task.framing.direction)


def _review_shots(shots, settings, catalog, use_llm):
    if len(shots) == settings.scene_count and sum(r["duration"] for r in shots) != settings.duration_seconds:
        raise _Rejected(f"请将分镜总时长调整至 {settings.duration_seconds} 秒")
    previous = []
    for row in shots:
        i = row["scene_index"]
        if not row["description"].strip():
            raise _Rejected(f"第 {i} 镜缺少画面，请明确主体、环境和动作")
        try:
            ids = chosen_elements(row, catalog)
        except ValueError as exc:
            raise _Rejected(str(exc) + "，请只使用清单中的 ID") from exc
        if not settings.voiceover:
            row["dialogue_or_voiceover"] = ""
        if settings.audio_mode in {"silent", "music"}:
            row["sfx"] = ""
        if use_llm:
            # The critic and the binding tool should inspect the same effective IDs.
            row["element_ids"] = ids
            content = {k: v for k, v in row.items() if k != "scene_index"}
            if content in previous:
                first = shots[previous.index(content)]["scene_index"]
                raise _Rejected(f"第 {i} 镜与第 {first} 镜完全重复，请明确各镜的动作或构图区别")
            previous.append(content)


def _review(key, result, ids, settings, inputs, *, use_llm=False):
    if key in ("outline_gen", "story_gen") and (not isinstance(result, str) or not result.strip()):
        raise _Rejected("需要非空的完整文本")
    if key in _SCHEMAS:
        try:
            rows = _SCHEMAS[key].validate_python(result)
        except ValidationError as exc:
            field = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
            raise _Rejected(f"请按字段规范修正 {field or '列表格式'}") from exc
        result = [row.model_dump() for row in rows]
    if key == "key_elements":
        names = set()
        for row in result:
            row["name"] = row["name"].strip()
            identity = (row["type"], identity_key(row["name"]))
            aliases = {}
            for name in row.get("aliases", []):
                alias = identity_key(name)
                if alias and alias != identity[1] and len(name.strip()) <= 70:
                    aliases.setdefault(alias, name.strip())
            row["aliases"] = list(aliases.values())
            if not row["name"] or len(row["name"]) > 200 or identity in names:
                raise _Rejected("同类要素名称应唯一且为 1 至 200 个字符，请检查要素提取结果")
            names.add(identity)
    if BY_ID[key].scope == "scene":
        if not isinstance(result, list) or any(not isinstance(r, dict) for r in result):
            raise _Rejected("需要结构化镜头列表")
        if [row.get("scene_index") for row in result] != ids:
            raise _Rejected(f"请按顺序返回镜头编号 {ids}，不要遗漏或重复")
        if key == "storyboard":
            _review_shots(result, settings, element_catalog(inputs.get("key_elements", [])), use_llm)
        if key == "generate_ref_images" and any(
            not r.get("first_frame_url") or (
                inputs.get("_frames", {}).get(r["scene_index"], {}).get("mode", settings.frame_mode) == PAIR
                and not r.get("last_frame_url"))
            for r in result
        ):
            raise _Rejected("参考帧不完整")
        if key == "video_generation" and any(not r.get("video_url") for r in result):
            raise _Rejected("缺少片段地址")
        if key == "quality_check" and not all(r.get("passed") is True for r in result):
            raise _Rejected("片段未通过质检")
    if not result and key != "key_elements":
        raise _Rejected("工具未返回产物")
    return result


class Specialist:
    def __init__(self, key: str, plan: Plan, inputs: dict, ids: list[int]):
        if key not in plan.nodes or key not in BY_ID or key not in TOOLS:
            raise ValueError("未授权的专业工具")
        self.key = key
        self.name = f"{BY_ID[key].agent} #{uuid4().hex[:12]}"
        self.tool = TOOLS[key]
        self.ids = ids.copy()
        self.inputs = tool_context(key, inputs, ids)
        self.plan = plan.model_copy(deep=True, update={"nodes": [key], "pause_after": "", "reply": ""})
        self.memory = [self.name, "全片" if ids == [0] else "镜头 " + "、".join(map(str, ids))]

    def run(self):
        feedback = ""
        draft = None
        for attempt in range(2):
            task = Task(self.plan.model_copy(deep=True), deepcopy(self.inputs), self.ids.copy())
            if draft is not None:
                task.inputs["_repair_draft"] = draft
            if feedback:
                task.plan.instruction = f"{task.plan.instruction}\n上轮复核意见：{feedback}"
            try:
                result = self.tool(task)
                if self.plan.use_llm and self.key in {"brief", "outline_gen", "story_gen"}:
                    _review_writing(self.key, result, task)
                result = _review(self.key, result, self.ids, self.plan.settings, self.inputs,
                                 use_llm=self.plan.use_llm)
                if self.key == "storyboard" and self.plan.use_llm:
                    try:
                        verdict = critique(task, result)
                    except LLMStructuredParseError:
                        raise ValueError("分镜复核回复格式无效，已停止，未自动重写分镜") from None
                    if not verdict.accepted:
                        draft = result
                        raise _Rejected("分镜复核意见 · " + verdict.feedback)
                    task.notes.append("分镜复核 · " + verdict.feedback)
            except LLMStructuredParseError:
                feedback = "请严格按指定 JSON 结构输出"
            except _Rejected as exc:
                feedback = str(exc)
            except ValueError as exc:
                # Only known, correctable shot design errors allow a second attempt.
                if self.key == "storyboard" and str(exc).startswith("分镜构图不符"):
                    feedback = str(exc)
                elif self.key == "storyboard" and str(exc).startswith("模型返回 ") and "需要按选中编号" in str(exc):
                    feedback = f"请只返回镜头 {self.ids}，保持镜头数量和编号"
                else:
                    raise
            else:
                self.memory.extend(task.notes)
                self.memory.append("修正后复核通过" if attempt else "产物复核通过")
                return result, " · ".join(self.memory)
            self.memory.append(feedback)
            if attempt or self.key not in _REPAIRABLE:
                raise ValueError(" · ".join([*self.memory, "已停止，等待处理"]))
            self.memory.append("仅修正本步骤一次")


def invoke(key: str, plan: Plan, inputs: dict, ids: list[int]) -> tuple[object, str, float]:
    started = perf_counter()
    with text_profile(plan.use_llm):
        result, detail = Specialist(key, plan, inputs, ids).run()
    return result, detail, round((perf_counter() - started) * 1000, 1)
