"""Carry explicit delivery instructions across a human clip or edit decision."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents import footage_review, mix_planning
from agents.revisions import COPY_EDIT, delivery_edits
from agents.shot_scope import normalize
from graphs.studio import DirectorGoal, GoalLimits, Plan
from services.studio_edit import film_shots


class Delivery(BaseModel):
    """A preview request. It grants no execution, generation or model permissions."""
    model_config = ConfigDict(extra="forbid", strict=True)
    deliverable: Literal["manifest", "mp4"]
    resolution: Literal["auto", "480p", "720p", "1080p", "4k"] = "auto"
    audio: Literal["auto", "narration", "source"] = "auto"
    require_review: bool = False
    require_voice_review: bool = False
    limits: GoalLimits = Field(default_factory=GoalLimits)
    instruction: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def validate_options(self):
        if self.deliverable == "manifest" and (self.audio != "auto" or self.resolution != "auto"
                                              or self.require_review or self.require_voice_review):
            raise ValueError("剪辑清单不导出文件。请单独指定 MP4 的声音、审片或分辨率要求")
        if self.require_voice_review and self.audio != "narration":
            raise ValueError("旁白试听定版需要使用配音交付")
        return self


_FILM = re.compile(
    r"(?:先|再|并|然后|最后|接着|确认后|之后)?(?:自动)?(?:导出|输出|交付|合成|做成|生成)"
    r"(?:一[个份段])?(?:本地)?(480p|720p|1080p|4k)?(?:的)?mp4(?:成片|文件)?", re.I)
_LIST = re.compile(r"(?:先|只|再|并|然后|最后|接着|确认后)?(?:给我)?(?:预览|看|生成|出|输出)?剪辑清单")
_PICTURE_REVIEW = re.compile(r"(?:先|需|需要|等我)?(?:人工审片|逐镜审片|逐镜确认画面)(?:通过|确认)?")
_VOICE_REVIEW = re.compile(r"(?:先)?(?:旁白|配音)?(?:先|逐镜)?(?:试听定版|试听确认|确认旁白|确认配音|旁白定版|配音定版)")
_NARRATE = re.compile(r"(?:再|并|先)?(?:自动配音|本地配音|自动旁白|使用定版旁白)")
_ORIGINAL = re.compile(r"(?:只|仅)?(?:保留原声|不要配音|不配音|无需配音)")
_NO_EXPORT = re.compile(r"(?:先不|不|暂不|禁止|不要|不必|无需)(?:再|自动)?(?:导出|输出|交付|合成)(?:mp4|成片)?", re.I)


def split_request(message: str, limits: GoalLimits, *, creating_shots=False):
    """Recognize only explicit post-production clauses after an editorial command.

    Keep the main command intact, including order, repeated references and decimal
    timecodes. Ordinary conversation is always handled by the standard director.
    """
    text = normalize(message)
    if (not (COPY_EDIT.match(text) or mix_planning.requested(text) or footage_review.FIX.match(text) or
             re.search("候选|试拍|素材短片|粗剪|自动剪|智能剪|剪辑顺序|镜头顺序|片段顺序|只剪|仅剪|截取|(?:剪辑|时间线).*引用|"
                       "(?:按|根据|配合)已?定版的?(?:旁白|配音)(?:时长)?(?:自动)?(?:调整|延长|修复)|"
                       "按.+(?:剪辑|重排|拼接|剪成)|(?:把|将)第.+(?:放到|放在|移到)", text))
            or re.search(r"[?？]|能否|如何|怎么|只讨论|只分析|可以吗", text)):
        return message, None
    clauses = re.split(r"[，,。；;\n]", text)
    if len(clauses) < 2:
        return message, None
    # A first cut establishes the project's sound mode even when stopping at
    # the manifest. Do not treat that edit as an MP4 export option.
    draft_sound = creating_shots and any(_LIST.fullmatch(c) for c in clauses[1:])
    rest = [clauses[0]]
    destinations, resolutions, audio = set(), set(), set()
    review = voice_review = no_export = False
    for clause in filter(None, clauses[1:]):
        if _LIST.fullmatch(clause):
            destinations.add("manifest")
            continue
        # A human checkpoint can also be part of the same clause as the export.
        if gate := re.match(r"(.+?)(?:后|再|后再)(?=(?:自动)?(?:导出|交付|合成|输出))", clause):
            if _PICTURE_REVIEW.fullmatch(gate[1]):
                review = True
                clause = clause[gate.end():]
            elif _VOICE_REVIEW.fullmatch(gate[1]):
                voice_review = True
                audio.add("narration")
                clause = clause[gate.end():]
        if result := _FILM.fullmatch(clause):
            destinations.add("mp4")
            if result[1]:
                resolutions.add(result[1].lower())
        elif _NO_EXPORT.fullmatch(clause):
            no_export = True
        elif _PICTURE_REVIEW.fullmatch(clause):
            review = True
        elif _VOICE_REVIEW.fullmatch(clause):
            voice_review = True
            audio.add("narration")
        elif draft_sound and (_NARRATE.fullmatch(clause) or _ORIGINAL.fullmatch(clause)):
            rest.append("配音" if _NARRATE.fullmatch(clause) else "仅原声")
        elif _NARRATE.fullmatch(clause):
            audio.add("narration")
        elif _ORIGINAL.fullmatch(clause):
            audio.add("source")
            if clause == "保留原声":
                rest.append(clause)
        else:
            rest.append(clause)
    if not destinations:
        return message, None
    if len(destinations) != 1 or len(resolutions) > 1 or len(audio) > 1 or no_export and "mp4" in destinations:
        raise ValueError("交付要求冲突，请指定一个交付目标、一种声音方式和一种分辨率。尚未修改项目")
    delivery = Delivery(deliverable=destinations.pop(), audio=next(iter(audio), "auto"),
                        resolution=next(iter(resolutions), "auto"), require_review=review,
                        require_voice_review=voice_review, limits=limits, instruction=message)
    return "，".join(rest), delivery


def text_plan(command: str, state: dict, delivery: Delivery) -> Plan | None:
    """Confirm the copy first. Re-evaluate the film only after the user saves it."""
    changes = delivery_edits(command, delivery.instruction, state, film_shots(state))
    if not changes:
        return None
    if any(c.field == "dialogue_or_voiceover" for c in changes):
        mix = (state.get("edit_decision") or {}).get("mix")
        if (not state["settings"]["voiceover"] or delivery.audio == "source" or
                delivery.deliverable == "mp4" and mix and not mix["narration"]):
            raise ValueError("本次改稿包含旁白，请先开启旁白模式并核对混音，或仅修改字幕")
    return Plan(revision=state["revision"], settings=state["settings"], nodes=[], changes=changes,
                message=delivery.instruction, scene_indexes=sorted({c.scene_index for c in changes}),
                reply=f"拟修改 {len(changes)} 处文案，保留现有画面。先核对差异，保存后按新版本预览交付。"
                      "本次只保存文字，不生成媒体或导出文件。")


_LOCAL = ["quality_check", "voiceover", "subtitles", "timeline", "video_integration", "asset_management"]


def pending_export_mode(state):
    """A confirmed mix can change the local audio bed, but cannot remove an audition gate."""
    task = state.get("director_task") or {}
    previous = state["run"]["plan"]
    original = task.get("export_mode", previous.get("export_mode", "mock"))
    mix = (state.get("edit_decision") or {}).get("mix")
    if task.get("deliverable") == "mp4" and mix and not task.get("require_voice_review"):
        return "narration" if mix["narration"] else "source"
    return original


def can_continue(state, request: Delivery) -> bool:
    """Resume compatible local work, retaining the original limits and all its checkpoints."""
    task, run = state.get("director_task") or {}, state.get("run") or {}
    if (request.deliverable != "mp4" or task.get("deliverable") != "mp4"
            or run.get("goal_id") != task.get("id") or run.get("status") not in {"paused", "failed"}
            or "video_integration" not in run.get("pending", []) or set(run["pending"]) - set(_LOCAL)):
        return False
    plan = run["plan"]
    return (request.resolution in {"auto", plan["export_resolution"]}
            and request.audio in {"auto", pending_export_mode(state)}
            and (not request.require_review or task["require_review"])
            and (not request.require_voice_review or task.get("require_voice_review"))
            and all(run.get("ceilings", {}).get(k, v + 1) <= v
                    for k, v in request.limits.model_dump(exclude_none=True).items())
            and set(film_shots(state)) <= set(task.get("delivery_shots") or film_shots(state)))


def local_plan(state, request: Delivery) -> Plan:
    """Build from the saved version, never the proposed cuts or the candidate list."""
    manifest = request.deliverable == "manifest"
    settings = state["settings"]
    mix = (state.get("edit_decision") or {}).get("mix")
    mode = settings["audio_mode"]
    if manifest:
        mode = "mock"
    elif mix:
        mode = "narration" if mix["narration"] else "source"
        if request.audio not in {"auto", mode}:
            raise ValueError("交付声音与保存的混音不一致，请先在剪辑台核对旁白音量")
    elif request.audio != "auto":
        if mode in {"music", "silent"} or request.audio == "narration" and not settings["voiceover"]:
            raise ValueError("交付声音与项目声音模式冲突，请先在项目参数中核对声音模式")
        mode = request.audio
    goal = DirectorGoal(deliverable=request.deliverable, allow_gaps=manifest,
                        forbidden=["generate_ref_images", "video_generation"],
                        require_review=request.require_review, require_voice_review=request.require_voice_review)
    return Plan(revision=state["revision"], settings=settings, nodes=_LOCAL[:-1] if manifest else _LOCAL,
                goal=goal, goal_limits=request.limits, reuse_valid=True, local_speech=request.require_voice_review,
                instruction=request.instruction, export_mode=mode, export_resolution=request.resolution,
                reply="按已保存的剪辑和实际采用的片段重新核对。" +
                      ("缺片位置保留时长，仅输出剪辑清单。" if manifest else
                       "缺少原片或必要的人工确认时会暂停。仅在本机合成 MP4。") + "不会补图或补拍。")
