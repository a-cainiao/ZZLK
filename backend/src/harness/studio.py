"""A scoped tool scheduler. Planning and actual dispatch share the same dependency checks."""
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Event, Lock
from time import perf_counter
from uuid import uuid4

from pydantic import TypeAdapter

from agents import speech_repair
from agents.project_review import memory_conflicts
from agents.specialist import invoke as _invoke, tool_context
from graphs.state import StoryboardScene
from graphs.studio import BY_ID, DEPS, DOWNSTREAM, Plan
from harness import auto_delivery, experiments, goals
from harness.continuation import held_work
from services.media_policy import IncompleteImagePair
from services.offline_speech import SpeechTooLong
from services.project_media import (
    SELECTED_VOICES, ClipIntegrityError, fit_voice, missing_speech, music_issue, take_pcm, verify_take, voice_capacities,
)
from services.seedance import VideoDefaults, shot_spec
from services.video_cost import describe, video_plan
from services.asset_matching import preferred_assets
from services.shot_design import (
    PAIR, assignment, binding_preview, chosen_elements, element_catalog, frame_decision, media_input_context, planned_frames,
    verify_bindings,
)
from services.studio_artwork import ArtworkOrder, ArtworkRequest, generate_artwork, prepare_artwork
from services.asset_video import ClipOrder, ClipRequest, generate_clip, prepare_clip
from services.studio_assets import ShotAssets, selected_cards
from services.studio_generation import media_capabilities, sign_preview, validate_generation, verify_preview, verify_signature
from services.studio_models import execution_models, max_text_requests, rack
from services.studio_store import Conflict, StudioStore
from services.studio_usage import capture_calls
from services.studio_runtime import RESOURCES, DispatchPaused, asset_charge, plan_charges
from services.studio_edit import film_shots, stale_inspections, timeline_issue, validate_mix, verify_versions


class _ResourcePools:
    """A waiting SQLite ticket must never occupy a different resource's only worker."""
    def __init__(self):
        # Threads start on demand. SQLite still enforces the shared per-resource
        # limits, including separate Studio processes and artwork requests.
        self._pools = {name: ThreadPoolExecutor(max_workers=4, thread_name_prefix=f"studio-{name}")
                       for name in RESOURCES}

    def __getitem__(self, resource):
        return self._pools[resource]

    def shutdown(self):
        for pool in self._pools.values():
            pool.shutdown()


def _run_tool(key, plan, inputs, ids, calls, runtime, job, halted):
    with runtime.dispatch(job, key, ids[0], goals.resource(key), halted=halted), capture_calls(calls):
        return _invoke(key, plan, inputs, ids)


@dataclass
class _Assignment:
    """A tool keeps its own input checkpoint while other branches advance."""
    node: str
    ids: list[int]
    revision: int
    provenance: dict
    delegation: dict | None
    calls: list = field(default_factory=list)
    started: float = field(default_factory=perf_counter)


def _ready_steps(run, plan):
    pending, active = run["pending"], run["active"]
    if plan.pause_after:
        return [] if active else pending[:1]
    ready = [n for n in pending if n not in active and not set(DEPS[n]).intersection(pending)]
    if active:
        # Keep free, independent post-production moving. Do not start another
        # submission, export or model call while a sibling can still fail.
        ready = [n for n in ready if n in goals.DELIVERY_SCENE_STEPS or n == "asset_binding"]
    return ready[:2 - len(active)]


def goal_budget(state, plan, video_plan):
    """Keep the tightest confirmed limit throughout the same objective, including pauses."""
    run = state.get("run")
    goal = None
    if plan.resume_id and run and plan.resume_id == run["id"]:
        goal = run.get("goal_id", run["id"])
        limits = dict(run.get("ceilings", {}))
    else:
        limits = plan.goal_limits.model_dump(exclude_none=True)
    # The workbench default can be lower than the amount stated in chat. It
    # must also apply between two shots when actual usage exceeds the quote.
    caps = (limits.get("video_fen"), plan.video_budget_fen, video_plan.get("budget_fen") if plan.real_video else None)
    if any(cap is not None for cap in caps):
        limits["video_fen"] = min(cap for cap in caps if cap is not None)
    return goal, limits


def indexes(count: int) -> list[int]:
    return list(range(1, count + 1))


def expected(key, count, targets):
    if BY_ID[key].scope == "project":
        return [0]
    return targets or indexes(count)


def status(state):
    count = state["settings"]["scene_count"]
    result = {}
    for key in DEPS:
        valid = state["valid"].get(key, [])
        if valid:
            result[key] = "success" if valid == expected(key, count, []) else "partial"
        else:
            result[key] = "stale" if key in state["outputs"] else "idle"
    run = state.get("run")
    if run and run["status"] in ("running", "failed"):
        for key in run["active"]:
            result[key] = run["status"]
    return result


def protected(state, key: str, ids: list[int]) -> None:
    locked = set(state.get("locks", {}).get(key, []))
    affected = locked if 0 in ids else locked.intersection(ids)
    if affected:
        detail = "、".join(map(str, sorted(affected)))
        raise ValueError(f"{BY_ID[key].label}的第 {detail} 镜已锁定，请先在镜头素材中解锁或复用该版本")


def clear_result(state, key: str, ids: list[int]) -> None:
    protected(state, key, ids)
    if key == "generate_ref_images" and state.get("retained_first"):
        state["retained_first"] = [] if 0 in ids else sorted(set(state["retained_first"]) - set(ids))
    valid = state["valid"].get(key, [])
    state["valid"][key] = [] if 0 in ids or BY_ID[key].scope == "project" else sorted(set(valid) - set(ids))


def invalidate(state, key, ids):
    # Project-wide edits affect all shots. A changed shot invalidates the final mix.
    for child in DOWNSTREAM[key]:
        clear_result(state, child, ids)


def validate_inputs(state, key, ids, *, manifest_gaps=()):
    missing = []
    for dep in DEPS[key]:
        need = film_shots(state) if key == "timeline" else expected(
            dep, state["settings"]["scene_count"], [] if ids == [0] else ids)
        gap = set(need) - set(state["valid"].get(dep, []))
        if key == "timeline" and dep == "quality_check":
            gap.difference_update(manifest_gaps)
        if gap:
            scope = "" if 0 in gap else "（镜头 " + "、".join(map(str, sorted(gap))) + "）"
            missing.append(BY_ID[dep].label + scope)
    return missing


def apply_settings(state, plan):
    new_settings = plan.settings.model_dump()
    previous = state["settings"]
    if plan.configure_frames:
        if any(previous.get(k) != v for k, v in new_settings.items() if k not in {"frame_mode", "frame_overrides"}):
            raise ValueError("只允许调整参考帧设置")
        if plan.scene_indexes:
            selected = set(plan.scene_indexes)
            if previous["frame_mode"] != new_settings["frame_mode"] or any(
                previous.get("frame_overrides", {}).get(i) != new_settings["frame_overrides"].get(i)
                for i in indexes(new_settings["scene_count"]) if i not in selected
            ):
                raise ValueError("参考帧设置超出选中的镜头")
    if any(i > new_settings["scene_count"] for asset in state.get("assets", []) for i in asset["scene_indexes"]):
        raise ValueError("已有素材绑定了超出新镜头数的镜头，请先修改素材适用范围")
    if state["outputs"] and any(previous.get(key, "") != new_settings[key] for key in (
        "user_request", "ratio", "scene_count", "duration_seconds", "style", "audience", "requirements"
    )):
        if "brief" not in plan.nodes:
            raise ValueError("项目参数已改变，请将主题策划加入计划")
        for key in state.get("locks", {}):
            protected(state, key, [0])
        state["valid"] = {}
        state["outputs"] = {}
        state.pop("video_versions", None)
        state.pop("voice_versions", None)
        state.pop("voice_approvals", None)
        state.pop("edit_decision", None)
        state["origins"] = {}
        state["locks"] = {}
        state.pop("retained_first", None)
    if any(new_settings[k] != previous.get(k, "") for k in ("music_key", "music_name")):
        raise ValueError("请在镜头素材中上传或替换本项目的背景音乐")
    if (previous["voiceover"] != new_settings["voiceover"] or
            previous.get("audio_mode", "narration" if previous["voiceover"] else "source") != new_settings["audio_mode"]):
        clear_result(state, "voiceover", [0])
        invalidate(state, "voiceover", [0])
    if (previous["frame_mode"] != new_settings["frame_mode"] or
            previous.get("frame_overrides") != new_settings["frame_overrides"]):
        # Imported frames and clips are explicit overrides. A new default must not discard them.
        imported = {r["scene_index"] for r in state["outputs"].get("video_generation", [])
                    if r.get("source") == "local"}
        shots = {s["scene_index"]: s for s in state["outputs"].get("storyboard", [])}
        incomplete = []
        restored = []
        for row in state["outputs"].get("generate_ref_images", []):
            i = row["scene_index"]
            if i in imported or row.get("source") == "local" or row.get("last_frame_url"):
                continue
            need_pair = frame_decision(new_settings, i, shots.get(i))["mode"] == PAIR
            if not need_pair and i in state.get("retained_first", []):
                restored.append(i)
            if (need_pair and i in state["valid"].get("generate_ref_images", []) and row.get("first_frame_url")
                    and frame_decision(previous, i, shots.get(i))["mode"] != PAIR):
                incomplete.append(i)
        if restored:
            state["valid"]["generate_ref_images"] = sorted(set(state["valid"].get("generate_ref_images", [])) | set(restored))
            state["retained_first"] = sorted(set(state["retained_first"]) - set(restored))
        if incomplete:
            clear_result(state, "generate_ref_images", incomplete)
            invalidate(state, "generate_ref_images", incomplete)
            state["retained_first"] = sorted(set(state.get("retained_first", [])) | set(incomplete))
    state["settings"] = new_settings
    if plan.changes:
        shots = deepcopy(state["outputs"].get("storyboard", []))
        for change in plan.changes:
            if change.scene_index not in state["valid"].get("storyboard", []):
                raise ValueError("只能修改有效的分镜")
            shot = shots[change.scene_index - 1]
            if change.field == "description":
                for name in ("visual_action", "ai_visual_prompt"):
                    if shot[name] == shot["description"]:
                        shot[name] = change.value
            shot[change.field] = change.value
        edit(state, "storyboard", shots)


def _reusable(state, plan: Plan, key: str, defaults: VideoDefaults) -> set[int]:
    if plan.export_mode != "mock" and key in ("video_integration", "asset_management"):
        return set()
    if (plan.goal and plan.goal.deliverable == "manifest" and key in {"video_integration", "asset_management"}
            and not state["outputs"].get("video_integration", {}).get("simulated", True)):
        return set()
    ids = set(state["valid"].get(key, []))
    source = {"voiceover": (plan.local_speech, "audio_url", "studio-speech://"),
              "generate_ref_images": (plan.real_images, "first_frame_url", "studio-reference://"),
              "video_generation": (plan.real_video, "video_url", "studio-clip://")}.get(key)
    if source and source[0]:
        ids = {s["scene_index"] for s in state["outputs"].get(key, [])
               if s["scene_index"] in ids and ((s.get(source[1]) or "").startswith(source[2])
                                               or key == "voiceover" and not s["text"].strip())}
    if key == "video_generation" and ids and not plan.keep_existing_video:
        for row in state["outputs"].get(key, []):
            i = row["scene_index"]
            if i not in ids or row.get("source") == "local" or i in state.get("locks", {}).get(key, []):
                continue
            previous = row.get("video_spec") or {}
            explicit = (plan.video_choice or plan.video_choices.get(i) or plan.settings.video_config
                        or plan.settings.video_overrides.get(i))
            if (previous or explicit) and (previous.get("model"), previous.get("resolution")) != shot_spec(plan, i, defaults):
                ids.remove(i)
    if key == "generate_ref_images" and ids:
        if plan.resume_id:
            ids.difference_update(int(i) for i in state["run"].get("retained_candidates", {}))
        shots = {s["scene_index"]: s for s in state["outputs"].get("storyboard", [])}
        for row in state["outputs"].get(key, []):
            i = row["scene_index"]
            if i in ids and frame_decision(state["settings"], i, shots.get(i))["mode"] == PAIR:
                end = row.get("last_frame_url") or ""
                if (not end and (row.get("source") != "local" or plan.tail_only)) or (
                        plan.real_images and not end.startswith("studio-reference://")):
                    ids.remove(i)
    return ids


def _required_scopes(state, plan: Plan, defaults: VideoDefaults) -> dict[str, list[int]]:
    """Walk back from requested outputs, stopping at reusable shot or project artifacts.

    A clip imported directly into shot 2 should never require images for shot 2 just
    because the other shots still need them. Explicitly selected branches remain
    limited to the user's selection, even when a downstream mix needs every shot.
    """
    count = plan.settings.scene_count
    requested = {key: expected(key, count, plan.scene_indexes) for key in plan.nodes}
    if not plan.reuse_valid:
        return requested
    if state.get("edit_decision") and "timeline" in requested:
        # Limit the backwards walk itself. Filtering only QC and sound after
        # planning could still schedule media for a shot removed from the cut.
        included = set(film_shots(state))
        for key, ids in requested.items():
            if BY_ID[key].scope == "scene":
                requested[key] = sorted(included.intersection(ids))
    if plan.real_images and "generate_ref_images" in requested and "video_generation" in requested:
        # Real frames upgrade placeholders, but an already adopted local clip
        # needs no upstream work. Otherwise forcing 07 below would invalidate
        # 08, replace the user's footage and charge for an unnecessary image.
        reusable = _reusable(state, plan, "video_generation", defaults)
        retained = {row["scene_index"] for row in state["outputs"].get("video_generation", [])
                    if row["scene_index"] in reusable and row["video_url"].startswith("studio-clip://")}
        requested["generate_ref_images"] = sorted(set(requested["generate_ref_images"]) - retained)
    parents = {parent for key in plan.nodes for parent in DEPS[key]}
    needed = {key: set() if key in parents else set(ids) for key, ids in requested.items()}
    # A cached final mix otherwise stops the reverse walk before it reaches
    # a clip whose model or resolution was changed in the video editor.
    for key, enabled in (("generate_ref_images", plan.real_images), ("video_generation", True),
                         ("voiceover", plan.local_speech)):
        if enabled and key in requested:
            needed[key].update(requested[key])
            # Only follow the requested descendants of the changed step.
            if set(requested[key]) - _reusable(state, plan, key, defaults):
                for child in DOWNSTREAM[key]:
                    if child in needed:
                        needed[child].update(requested[child])
    for key in reversed(plan.nodes):
        missing = needed[key].copy()
        missing.difference_update(_reusable(state, plan, key, defaults))
        if missing:
            for parent in DEPS[key]:
                if parent in needed:
                    wanted = set(requested[parent])
                    if 0 not in missing and 0 not in wanted:
                        wanted.intersection_update(missing)
                    needed[parent].update(wanted)
    return {key: sorted(ids) for key, ids in needed.items()}


def preview(state, plan: Plan, *, root=None, trial=False):
    if plan.revision != state["revision"]:
        raise Conflict("项目版本已变更，请重新预览")
    goals.validate_continuation(state, plan)
    remaining = {}
    if plan.resume_id:
        run = state["run"]
        if not run or run["id"] != plan.resume_id or run["status"] not in {"failed", "paused"}:
            raise Conflict("该检查点已更新，请重新选择继续")
        remaining = run.get("remaining", {})
    held = held_work(state, plan)
    check = deepcopy(state)
    if plan.source_assets:
        selected_cards(state["assets"], plan.source_assets)
    apply_settings(check, plan)
    selected_steps = plan.resume_nodes or plan.nodes
    if "voiceover" in selected_steps and plan.local_speech and plan.reuse_valid and (missing := missing_speech(root, check)):
        keep_recordings = {r["scene_index"] for r in check["outputs"].get("voiceover", [])
                           if r.get("source") in SELECTED_VOICES and plan.export_mode != "mock"}
        if plan.export_mode != "mock":
            keep_recordings.update(check.get("locks", {}).get("voiceover", []))
        selected = sorted(set(missing).intersection(plan.resume_scenes or plan.scene_indexes or missing) - keep_recordings)
        if selected:
            clear_result(check, "voiceover", selected)
            invalidate(check, "voiceover", selected)
    available_first = set(check["valid"].get("generate_ref_images", [])) | set(check.get("retained_first", []))
    scopes, errors, reused, missing_inputs = {}, [], {}, {}
    gaps = goals.manifest_gaps(check, plan, root)
    # Older projects may have structural QC only, with no file/range evidence.
    if "video_integration" in selected_steps and plan.export_mode != "mock" or (plan.reuse_valid and "quality_check" in selected_steps):
        needed = film_shots(check) if "video_integration" in selected_steps else (
            plan.resume_scenes or plan.scene_indexes or indexes(plan.settings.scene_count))
        stale = sorted(set(stale_inspections(check)).intersection(needed) - set(gaps))
        if stale:
            clear_result(check, "quality_check", stale)
            invalidate(check, "quality_check", stale)
            if "quality_check" not in plan.nodes:
                errors.append("请先检查第 " + "、".join(map(str, stale)) + " 镜当前剪辑区间，再更新时间线")
    timeline_warning = ""
    if (plan.reuse_valid and check["valid"].get("timeline")
            and {"timeline", "video_integration"}.intersection(selected_steps)):
        timeline_warning = timeline_issue(check, gaps)
        if timeline_warning:
            clear_result(check, "timeline", [0])
            invalidate(check, "timeline", [0])
            if "timeline" not in plan.nodes:
                errors.append(timeline_warning + "，请先更新剪辑时间线")
    count = plan.settings.scene_count
    defaults = rack.video_defaults() if "video_generation" in plan.nodes else VideoDefaults()
    required = _required_scopes(check, plan, defaults)
    if gaps and "quality_check" in required:
        required["quality_check"] = sorted(set(required["quality_check"]) - set(gaps))
    if check.get("edit_decision") and "timeline" in selected_steps:
        selected = set(film_shots(check))
        for step in ("quality_check", "voiceover", "subtitles"):
            if step in required:
                required[step] = sorted(set(required[step]) & selected)
        try:
            verify_versions(check)
        except ValueError as exc:
            errors.append(str(exc))
    deferred, blockers = goals.hold_for_inputs(check, plan, required, root)
    if plan.resume_scenes:
        # Keep existing input gates, but never let their project-wide deferred
        # work expand this dispatch. Unselected assignments live in held.
        deferred = {k: selected for k, ids in deferred.items()
                    if k in selected_steps and (selected := sorted(set(ids).intersection(plan.resume_scenes)))}
        required = {k: sorted(set(ids).intersection(plan.resume_scenes)) if k in selected_steps else []
                    for k, ids in required.items()}
    breakpoint_valid = None
    for key in plan.nodes:
        ids = required[key]
        if not ids:
            continue
        # Initial shot design is a single coherent list with a total duration constraint.
        new_bindings = (key == "asset_binding" and not check["outputs"].get("generate_ref_images")
                        and not check["outputs"].get("video_generation"))
        if (key == "storyboard" and not check["valid"].get(key)) or (new_bindings and not check["outputs"].get(key)):
            ids = indexes(count)
        if key == "asset_binding" and key in remaining and not run.get("supplied") and not check.get("edit_decision"):
            # The first binding can be broader than the original shot selection.
            # Its outstanding rows must survive a partially completed first pass.
            ids = remaining[key]
        if key in remaining:
            ids = sorted(set(ids).intersection(remaining[key]))
        if plan.resume_scenes:
            ids = sorted(set(ids).intersection(plan.resume_scenes))
        if plan.reuse_valid:
            saved = sorted(set(ids).intersection(_reusable(check, plan, key, defaults)))
            if saved:
                reused[key] = saved
                ids = sorted(set(ids) - set(saved))
        if not ids:
            continue
        protected(check, key, ids)
        if key == "video_generation" and goals.hold_for_frames(
                check, plan, ids, scopes, required, deferred, blockers, root):
            continue
        scopes[key] = ids
        missing = validate_inputs(check, key, ids, manifest_gaps=gaps)
        if missing:
            missing_inputs[key] = missing
        invalidate(check, key, ids)
        check["valid"][key] = sorted(set(check["valid"].get(key, [])) | set(ids))
        if key == plan.pause_after:
            breakpoint_valid = deepcopy(check["valid"])
    # Keep the full dependency walk for authorization and recovery. Only the
    # current segment can acquire resources, reserve costs or request consent.
    after_pause = {}
    if plan.pause_after in scopes:
        ordered = list(scopes)
        for key in ordered[ordered.index(plan.pause_after) + 1:]:
            after_pause[key] = scopes.pop(key)
    errors.extend(memory_conflicts(check, scopes))
    if check.get("edit_decision") and "timeline" in plan.nodes and set(scopes.get("video_generation", [])) & set(film_shots(check)):
        errors.append("计划会替换已剪辑片段，请先单独制作并重新确认剪辑决定")
    if plan.export_mode != "mock" and not plan.resume_scenes:
        mix = (check.get("edit_decision") or {}).get("mix")
        validate_mix(check["settings"], mix)
        if mix and bool(mix["narration"]) != (plan.export_mode == "narration"):
            if plan.goal and plan.goal.require_voice_review:
                errors.append("本任务要求旁白试听定版，请在剪辑台恢复旁白音量后继续")
            else:
                errors.append("导出声音选项与已保存混音不一致，请在剪辑台核对旁白音量")
    if plan.export_mode != "mock" and not plan.resume_scenes and not blockers and "video_integration" not in after_pause:
        if "video_integration" not in scopes:
            errors.append("请选择实际执行成片合成，不要复用已有清单")
        clips = check["outputs"].get("video_generation", [])
        local = {s["scene_index"] for s in clips if s.get("video_url", "").startswith("studio-clip://")
                 and s["scene_index"] in check["valid"].get("video_generation", [])}
        if plan.real_video:
            local.update(scopes.get("video_generation", []))
        selected = set(film_shots(check))
        if ("video_generation" in scopes and not plan.real_video) or not selected <= local:
            errors.append("本地导出需要所有镜头都使用实际视频。请导入片段或先选择剪辑清单")
        if plan.export_mode == "narration" and not plan.settings.voiceover:
            errors.append("请先在项目参数中开启旁白配音")
        if (plan.settings.audio_mode in {"music", "silent"} or plan.export_mode in {"music", "silent"}) and (
                plan.export_mode != plan.settings.audio_mode):
            errors.append("导出选项与项目声音模式不一致，请重新选择")
        if not plan.goal or plan.goal.deliverable != "mp4":
            if problem := music_issue(check, root):
                errors.append(problem)
        for report in check["outputs"].get("quality_check", []):
            i = report["scene_index"]
            if (i in selected and i in check["valid"].get("quality_check", []) and
                    i not in scopes.get("quality_check", []) and report.get("file_status") == "failed"):
                errors.append(f"第 {i} 镜文件检查失败，请先更换原片或重新检查")
        for row in clips:
            if (row["scene_index"] in selected and row.get("review", {}).get("verdict") == "rejected"
                    and row["scene_index"] not in scopes.get("video_generation", [])):
                errors.append(f"第 {row['scene_index']} 镜已退回，请先处理审片意见")
        if plan.export_mode == "narration":
            voices = {r["scene_index"]: r for r in check["outputs"].get("voiceover", [])}
            for i in selected:
                if voices.get(i, {}).get("source") not in SELECTED_VOICES:
                    continue
                if i in scopes.get("voiceover", []):
                    errors.append(f"第 {i} 镜已有选定的试听，请单独调整配音后再导出")
                elif str(i) not in check.get("voice_approvals", {}):
                    errors.append(f"第 {i} 镜的试听尚未定版，请先确认试听")
            # Match the sample boundaries in the final audio bed, including repeated cuts.
            capacities = voice_capacities((check.get("edit_decision") or {}).get("cuts")
                                          or check["outputs"].get("storyboard", []))
            for scene, take in check.get("voice_approvals", {}).items():
                i = int(scene)
                if i not in selected:
                    continue
                if i in scopes.get("voiceover", []) or i in scopes.get("storyboard", []):
                    errors.append(f"第 {scene} 镜已有试听意见，请先单独更新并确认配音再导出")
                elif root:
                    try:
                        voice = voices.get(i, {})
                        path = verify_take(root, state["id"], take, voice.get("text"), voice.get("audio_url"), i)
                        if i in capacities:
                            fit_voice(take_pcm(path, take), capacities[i], i)
                    except ValueError as exc:
                        errors.append(str(exc))
    for row in check["outputs"].get("generate_ref_images", []):
        i = row["scene_index"]
        if (i in scopes.get("video_generation", []) and i not in scopes.get("generate_ref_images", [])
                and row.get("review", {}).get("verdict") == "rejected"):
            errors.append(f"第 {i} 镜参考帧已退回，请先更新参考帧")
    if plan.pause_after and plan.pause_after not in scopes:
        errors.append("断点已被复用，请选择实际执行的步骤")
    if (plan.local_speech and "voiceover" in scopes and "storyboard" not in scopes
            and not (plan.goal and plan.goal.require_voice_review)
            and not any(r["dialogue_or_voiceover"].strip() for r in check["outputs"].get("storyboard", [])
                        if r["scene_index"] in scopes["voiceover"])):
        errors.append("当前范围内没有可试听的台词或旁白")
    invalidated = {}
    for key, valid in state["valid"].items():
        removed = set(valid) - set((breakpoint_valid if breakpoint_valid is not None else check["valid"]).get(key, []))
        if removed:
            invalidated[key] = sorted(removed)
    replaced = {key: sorted(set(ids).intersection(state["valid"].get(key, []))) for key, ids in scopes.items()}
    frame_plan = planned_frames(plan, check, scopes, available_first)
    binding_plan = binding_preview(check, scopes, errors)
    if plan.tail_only:
        missing = [str(i) for i, row in frame_plan.items() if not row.get("reuse_first_url")]
        if missing:
            label = "真实首帧" if plan.real_images else "有效首帧"
            errors.append("只补尾帧需要第 " + "、".join(missing) + " 镜的" + label + "，请先导入或准备首帧")
    # A dry run can diagnose an incomplete branch while testing another one.
    # Locks, explicit bans, review decisions and invalid scope still stop it.
    # Distinguish these from dispatch checks without parsing translated messages.
    trial_available = not errors and any(
        key not in missing_inputs and not set(DEPS[key]).intersection(scopes) for key in scopes
    )
    # Supplement only a fresh debug selection. Continuations and explicit
    # delivery gates must keep their own previously authorized dependencies.
    trial_can_fill = bool(not errors and missing_inputs.keys() & scopes.keys()
                          and not (plan.resume_id or plan.tail_only or plan.changes or plan.source_assets)
                          and not (deferred or blockers or gaps))
    errors[:0] = [f"{BY_ID[key].label}需要先完成" + "、".join(items)
                  for key, items in missing_inputs.items()]
    # A future video batch needs a fresh preview. No video reservation or
    # confirmation can be carried across the visual approval checkpoint.
    dispatch_plan = plan.model_copy(update={
        "real_images": plan.real_images and "generate_ref_images" not in after_pause
                       and (not plan.resume_scenes or "generate_ref_images" in scopes),
        "real_video": plan.real_video and "video_generation" not in deferred and "video_generation" not in after_pause
                      and (not plan.resume_scenes or "video_generation" in scopes),
    })
    images, videos, image_requests = validate_generation(dispatch_plan, check, scopes, errors, frame_plan, root=root)
    video = video_plan(plan, check, scopes, frame_plan, defaults)
    models = execution_models(plan, scopes)
    if plan.real_video:
        errors.extend(video["issues"])
        if video["items"]:
            models["video_generation"] = describe(video["items"])
    paid = dispatch_plan.real_images or dispatch_plan.real_video
    return dict(plan=plan, scopes=scopes, after_pause=after_pause, held=held, reused=reused, errors=errors,
                trial_available=trial_available, trial_can_fill=trial_can_fill, missing_inputs=missing_inputs,
                invalidated=invalidated, frame_plan=frame_plan,
                timeline_warning=timeline_warning,
                mix=(check.get("edit_decision") or {}).get("mix") if "video_integration" in plan.nodes else None,
                goal=goals.describe_goal(plan, scopes, reused, deferred, blockers, gaps),
                binding_plan=binding_plan,
                replaced={key: ids for key, ids in replaced.items() if ids},
                images=images, videos=videos, image_requests=image_requests,
                real_media=paid, models=models, video_plan=video,
                models_revision=rack.revision, max_text_requests=max_text_requests(plan, scopes),
                confirmation=sign_preview(state["id"], plan, video if plan.real_video else None)
                if paid and not errors and not trial else "")


def _record_takes(state, result, previous, *, voice=False):
    """Keep earlier media keys, never duplicate video files or provider URLs.

    The adopted version lives in outputs so the existing timeline stays authoritative.
    Explicitly re-adopting a version swaps it with the current take.
    """
    archive = state.setdefault("voice_versions" if voice else "video_versions", [])
    for row in result:
        i = row["scene_index"]
        current = previous.get(i)
        if voice and current and not current["audio_url"].startswith("studio-speech://"):
            current = None
        if current:
            current.setdefault("version_id", uuid4().hex)
            current.setdefault("version_number", 1)
            archive.append(current)
        if voice and not row["audio_url"].startswith("studio-speech://"):
            continue
        if row.get("version_id") and row.get("version_number"):
            archive[:] = [v for v in archive if v["version_id"] != row["version_id"]]
        else:
            number = max((v["version_number"] for v in archive if v["scene_index"] == i), default=0) + 1
            row.update(version_id=row.get("version_id") or uuid4().hex, version_number=number)


def merge_output(state, key, result, ids):
    protected(state, key, ids)
    if ids != [0]:
        if sorted(row["scene_index"] for row in result) != ids:
            raise ValueError("返回的镜头与执行范围不一致")
        combined = {row["scene_index"]: row for row in state["outputs"].get(key, [])}
        if key in {"video_generation", "voiceover"}:
            _record_takes(state, result, combined, voice=key == "voiceover")
        combined.update({row["scene_index"]: row for row in result})
        result = [combined[i] for i in sorted(combined)]
    if not result and key != "key_elements":
        raise ValueError("工具返回空产物")
    state["outputs"][key] = result
    if key == "generate_ref_images" and state.get("retained_first"):
        state["retained_first"] = sorted(set(state["retained_first"]) - set(ids))
    state["valid"][key] = sorted(set(state["valid"].get(key, [])) | set(ids))
    invalidate(state, key, ids)


def project_inputs(state, run, root):
    parent = (run.get("return_to") or {}).get("task") or {}
    plan = run.get("plan", {})
    # Check the same cut on the first audition as on a targeted repair.
    # Only a separate take made during debugging is a selected replacement.
    replacing = parent.get("export_mode") == "narration"
    checking = (plan.get("export_mode") == "narration" and plan.get("local_speech")
                and bool(state.get("edit_decision")))
    return {**state["outputs"], "_assets": state.get("assets", []), "_memory": state.get("memory", []),
            "_delivery_voice": replacing or checking, "_selected_voice": replacing,
            "_manifest_gaps": run.get("manifest_gaps", []),
            "_memory_context": state.get("memory_context", {}),
            "_frames": run.get("frame_plan", {}), "_videos": run.get("video_plan", {}).get("items", []),
            "_edit": state.get("edit_decision"), "_voices": state.get("voice_approvals", {}),
            "_project": (root, state["id"])}


def step_record(store: StudioStore, project: str, revision: int):
    """Return immutable inputs and only the output of this specific delegation."""
    after = store.get(project, revision)
    entry = next((row for row in after["logs"] if row.get("revision") == revision), None)
    if not entry:
        raise LookupError("此版本没有步骤记录")
    before = store.get(project, entry["input_revision"])
    key, ids = entry["node"], entry["scope"]
    def extract(state):
        output = state["outputs"].get(key)
        if ids == [0] or not output:
            return output
        return [r for r in output if r["scene_index"] in ids]

    return entry, before, extract(before), extract(after) if entry["status"] == "success" else None


def trace(store: StudioStore, project: str, revision: int):
    """Reconstruct one specialist's actual input and result from its immutable checkpoints."""
    entry, before, old, result = step_record(store, project, revision)
    key, ids = entry["node"], entry["scope"]
    plan = before["run"]["plan"]
    inputs = tool_context(key, project_inputs(before, before["run"], store.path.parent), ids)
    inputs.pop("_project", None)
    if "_assets" in inputs:
        # Match the writer's effective selection even when the full library
        # contains other characters or unused costumes.
        from tools.production import Task
        task_plan = Plan.model_validate(plan).model_copy(update={"nodes": [key]})
        inputs = Task(task_plan, inputs, ids).inputs

    return dict(entry=entry, inputs=inputs, settings=before["settings"], instruction=plan["instruction"],
                source_assets=plan.get("source_assets", []),
                use_llm=plan["use_llm"], before=old, after=result)


def after_edit(state: dict, override: str = "", scene: int | None = None):
    """Keep a paused debug plan. A manual replacement satisfies its pending task."""
    run = state.get("run")
    goals.after_manual_change(state, override, scene)
    if not run or run["status"] not in {"failed", "paused"}:
        state["run"] = None
        return
    if override and override in run["pending"]:
        ids = run.setdefault("remaining", {}).get(override)
        if not ids:
            ids = expected(override, state["settings"]["scene_count"], run["plan"]["scene_indexes"])
        remaining = [i for i in ids if i != scene] if scene is not None else []
        run["remaining"][override] = remaining
        if not remaining:
            run["pending"].remove(override)
        task = state.get("director_task")
        if task:
            if override in task["deferred"]:
                if remaining:
                    task["deferred"][override] = remaining
                else:
                    del task["deferred"][override]
            if (override == "video_generation" and not remaining and task.get("require_frame_review")
                    and task["deliverable"] != "mp4"):
                # A reference approval gates new video requests only. The
                # supplied clip has satisfied the last deferred submission.
                task["blockers"] = []
            task["checks"] = goals.progress(state)
    if not run["pending"]:
        task = state.get("director_task")
        if task and task["id"] == run.get("goal_id") and task["deliverable"] in {"steps", "audition"}:
            run.update(status="success", active=[], detail="已采用现有素材，完成剩余步骤")
            goals.finish(state, None)
            return
        state["run"] = None
        return
    run.update(status="paused", active=[], edited=True, detail="已保存手动修改，可预览剩余步骤")
    task = state.get("director_task")
    if task and task.get("require_frame_review"):
        task["checks"] = goals.progress(state)
        if task["status"] == "waiting_input":
            task.update(status="paused", detail="已更新参考帧或验收意见，请重新预览剩余步骤")


def edit(state, key, value, *, frame_settings=None):
    if key not in {"outline_gen", "story_gen", "storyboard", "asset_binding"}:
        raise ValueError("此节点不支持手动修改")
    old = state["outputs"].get(key)
    if key not in {"outline_gen", "story_gen"} and (not old or not state["valid"].get(key)):
        raise ValueError("请先执行此节点")
    ids = [0]
    if key in {"storyboard", "asset_binding"}:
        schema = list[StoryboardScene] if key == "storyboard" else list[ShotAssets]
        value = [s.model_dump() for s in TypeAdapter(schema).validate_python(value)]
        if [s["scene_index"] for s in value] != [s["scene_index"] for s in old]:
            raise ValueError("不能更改镜头编号，请在项目参数中调整镜头数")
        if key == "asset_binding":
            verify_bindings(value, state)
            # A new optional field on saved cards must not invalidate other shots
            # when the user edits a binding created by an earlier studio version.
            for previous in old:
                previous.update(ShotAssets.model_validate(previous).model_dump())
        if key == "storyboard":
            # Older projects predate explicit shot references. Normalize both
            # sides so editing a single shot does not invalidate the entire film.
            for previous in old:
                previous.update(StoryboardScene.model_validate(previous).model_dump())
            catalog = element_catalog(state["outputs"].get("key_elements", []))
            for row in value:
                chosen_elements(row, catalog)
            if sum(s["duration"] for s in value) != state["settings"]["duration_seconds"]:
                raise ValueError("分镜总时长必须与目标一致")
            if any(s["duration"] != prev["duration"] for s, prev in zip(value, old)):
                state["valid"]["subtitles"] = []
            for shot, previous in zip(value, old):
                changes = {name for name in shot if shot[name] != previous.get(name)}
                if not changes:
                    continue
                if shot["scene_index"] not in state["valid"][key]:
                    raise ValueError("不能直接修改已过期的镜头")
                if changes <= {"element_ids", "frame_recommendation", "frame_reason",
                               "first_frame_intent", "last_frame_intent", "motion_between_frames", "ai_visual_prompt"}:
                    affected = [shot["scene_index"]]
                    # A change of view (inside vs. outside) may change the files
                    # chosen for a card even when its element ID stays the same.
                    args = (catalog, state["assets"], state["settings"]["scene_count"],
                            preferred_assets(state["outputs"]))
                    rebind = "element_ids" in changes or assignment(shot, *args) != assignment(previous, *args)
                    visual = "asset_binding" if rebind else "generate_ref_images"
                    clear_result(state, visual, affected)
                    invalidate(state, visual, affected)
                    previous.update(shot)
                elif changes <= {"dialogue_or_voiceover", "caption", "sfx"}:
                    # An audio-only edit does not invalidate an approved image or video.
                    audio = "voiceover" if changes - {"caption"} else "subtitles"
                    affected = [shot["scene_index"]]
                    clear_result(state, audio, affected)
                    invalidate(state, audio, affected)
                    previous.update(shot)
                elif not changes.intersection({"duration", "dialogue_or_voiceover", "caption", "sfx"}):
                    affected = [shot["scene_index"]]
                    clear_result(state, "asset_binding", affected)
                    invalidate(state, "asset_binding", affected)
                    previous.update(shot)
        value = [s for s, prev in zip(value, old) if s != prev]
        ids = [s["scene_index"] for s in value]
        if set(ids) - set(state["valid"][key]):
            raise ValueError("不能直接修改已过期的镜头")
    elif not isinstance(value, str) or not value.strip() or len(value) > 100_000:
        raise ValueError("请输入 1 到 100000 个字符的文本")
    if ids:
        merge_output(state, key, value, ids)
    if key in {"outline_gen", "story_gen"}:
        state.setdefault("origins", {})[key] = "manual"
    elif key == "storyboard" and old:
        state.setdefault("origins", {})[key] = "mixed"
    if frame_settings is not None:
        # The timeline submits text and framing in one edit. Both affect
        # validity and must be applied before recomputing a paused run.
        apply_settings(state, Plan(revision=state["revision"], settings=frame_settings, nodes=["storyboard"]))
        if (run := state.get("run")) and run["status"] in {"paused", "failed"}:
            run["plan"]["settings"] = frame_settings.model_dump()
    after_edit(state, key if key in {"outline_gen", "story_gen"} else "")
    return state


class Harness:
    def __init__(self, store: StudioStore):
        self.store = store
        self._workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="director")
        self._tools = _ResourcePools()
        self._lock = Lock()
        self._active: dict[str, Event] = {}
        self.runtime = store.runtime

    def preview(self, state, plan, *, trial=False):
        estimate = preview(state, plan, root=self.store.path.parent, trial=trial)
        if estimate["trial_can_fill"] and not trial:
            try:
                _, _, added = experiments.with_upstream(state, plan, estimate, self.store.path.parent)
                estimate["trial_additions"] = added
            except ValueError as exc:
                estimate.update(trial_can_fill=False, trial_reason=str(exc))
        previous = state.get("run")
        if plan.resume_id and previous.get("supplied"):
            estimate["supplied"] = previous["supplied"]
        if suspended := goals.interrupted_by_debug(state, plan, estimate):
            estimate["return_to"] = suspended["label"]
        elif (previous and previous["status"] in {"paused", "failed"} and previous["pending"]
              and not plan.resume_id and not plan.configure_frames):
            estimate["replaces_run"] = dict(label=(state.get("director_task") or {}).get("label", "画布调试"),
                                             pending=previous["pending"])
        goal, limits = goal_budget(state, plan, estimate["video_plan"])
        charges = plan_charges(plan, estimate)
        if charges or plan.goal or limits:
            report = self.runtime.report(state["id"], charges, goal or "new", limits, read_only=trial)
            estimate["budgets"] = report["budgets"]
            estimate["errors"].extend(report["errors"])
            text_cap = limits.get("text_requests")
            if text_cap is not None and plan.use_llm:
                # A model-authored storyboard also needs its mandatory critique.
                minimum = sum(2 if k == "storyboard" else 1 for k in estimate["scopes"]
                              if goals.resource(k) == "text")
                if minimum + report["budgets"]["goal"]["used"]["text_requests"] > text_cap:
                    estimate["errors"].append("本次导演任务的文本请求限额不足，未启动制作")
        if plan.resume_id and self.runtime.unsettled(plan.resume_id):
            # A switch to simulation can remove every charge from this preview.
            # The previous receipt must still be reconciled before replacing its
            # checkpoint. Independent offline debugging remains available.
            if not any("未核对的提交" in msg for msg in estimate["errors"]):
                estimate["errors"].append("原任务有未核对的提交，请先在「任务与费用」核对后继续")
        if estimate["errors"]:
            estimate["confirmation"] = ""
        return estimate

    def _submit(self, pool, job, action, state, *args):
        heartbeat = self.runtime.heartbeat(job)

        def execute():
            with self.runtime.ownership(job, heartbeat):
                action(state, *args)

        try:
            pool.submit(execute)
        except RuntimeError:
            heartbeat.set()
            self._active.pop(state["id"], None)
            with self.runtime.db(write=True) as db:
                self.runtime.release(db, job)
            raise Conflict("执行队列不可用，已释放未发送的预占额度，请刷新") from None

    def submit_canvas(self, project, job, kind, execute):
        """Canvas jobs already hold an atomic lease and have their own result journal."""
        self._submit(self._tools[kind], job, lambda _: execute(), {"id": project})

    def get(self, project: str):
        # Read the lease and revision in a single snapshot. A worker may finish
        # between two SELECTs, making its preceding checkpoint look interrupted.
        state, owner = self.store.get(project, current_owner=True)
        run = state["run"]
        if run and run["status"] == "running" and owner != run["id"]:
            # The process can exit between the last result checkpoint and
            # writing the final summary. Never run an already saved tool again.
            finished = not run["pending"] and not run["active"]
            run.update(status="success" if finished else "paused", active=[],
                       detail="已从最后的执行记录恢复结果" if finished else "进程中断，可从最近的检查点继续")
            if task := state.get("director_task"):
                if not finished and self.runtime.unsettled(run["id"]):
                    run["detail"] = "进程中断，存在未核对的媒体请求，请先在「任务与费用」核对"
                    goals.finish(state, self.store.path.parent, pending_cost=True)
                else:
                    goals.finish(state, self.store.path.parent)
                if finished and task.get("status") == "completed":
                    task["result_revision"] = state["revision"]
                for item in task["delegations"]:
                    if item["status"] == "running":
                        item["status"] = "interrupted"
            else:
                goals.finish(state, self.store.path.parent)
            goals.return_from_debug(state, self.store.path.parent)
        job = state.get("artwork")
        if job and job["status"] == "running" and (not owner or owner != job.get("id")):
            job.update(status="failed", detail="上次素材任务中断，可能已经计费。请先核对供应商记录。")
        if not owner:
            goals.check_delivery_file(state, self.store.path.parent)
        return state

    def writable(self, project, revision):
        state = self.get(project)
        if self.runtime.active(project) or state["revision"] != revision:
            raise Conflict("项目运行中或版本已更新，请刷新后再试")
        return state

    @staticmethod
    def recheck_restored_sources(state, names):
        """Retire failed QC for exactly the inputs a waiting goal can recheck."""
        run, task = state.get("run") or {}, state.get("director_task") or {}
        if (task.get("deliverable") != "mp4" or task.get("id") != run.get("goal_id")
                or run.get("status") not in {"paused", "failed"} or "quality_check" not in run.get("pending", [])):
            return
        shots = {r["scene_index"] for r in state["outputs"].get("video_generation", [])
                 if r["video_url"].startswith("studio-clip://")
                 and "footage/" + r["video_url"].removeprefix("studio-clip://") in names}
        shots.intersection_update(run["remaining"]["quality_check"], state["valid"].get("video_generation", []))
        changed = [r["scene_index"] for r in state["outputs"].get("quality_check", [])
                   if r["scene_index"] in shots and r.get("file_status") == "failed"]
        if changed:
            clear_result(state, "quality_check", changed)
            invalidate(state, "quality_check", changed)
            goals.after_manual_change(state)
            detail = "第 " + "、".join(map(str, changed)) + " 镜已补回原片，请预览复检与剩余步骤"
            task.update(detail=detail)
            run.update(detail=detail, edited=True)

    def cancel(self, project):
        with self._lock:
            event = self._active.get(project)
            if event:
                event.set()
        return {"requested": self.runtime.pause(project) or bool(event)}

    def configure_models(self, update):
        with self._lock:
            if self._active or self.runtime.active():
                raise Conflict("有项目正在运行，请在暂停或完成后修改模型设置。")
            return rack.save(update)

    def start_artwork(self, project: str, request: ArtworkRequest | ClipRequest, confirmation: str):
        """Reserve one project revision before submitting one library candidate. Never auto-retry."""
        with self._lock:
            state = self.writable(project, request.revision)
            step = "video_generation" if isinstance(request, ClipRequest) else "generate_ref_images"
            if conflicts := memory_conflicts(state, {step: [0]}):
                raise ValueError("。".join(conflicts))
            if isinstance(request, ClipRequest):
                order, errors = prepare_clip(state, request, self.store.path.parent)
                if errors:
                    raise ValueError(" ".join(errors))
                job = dict(kind="clip", name="素材短片", detail="正在生成一段独立短片，请勿重复提交")
            else:
                if not media_capabilities()["images"]:
                    raise ValueError("请先在设置中开启真实生图")
                order = prepare_artwork(state, request, self.store.path.parent)
                job = dict(kind="image", name=order.name, card_id=order.card_id, version=order.version,
                           view=order.view, detail="正在生成 1 张基准图，请勿重复提交")
            verify_signature(project, order, confirmation)
            job_id = uuid4().hex
            charge = asset_charge(order)
            goal, limits = goals.asset_budget(state)
            state["artwork"] = dict(job, status="running", model=order.model, id=job_id)
            state = self.store.save(state, f"提交素材任务 · {job['name']}",
                                    dispatch=dict(job=job_id, charges=[charge], goal=goal, ceilings=limits))
            self._active[project] = Event()
            self._submit(self._tools[charge.kind], job_id, self._make_artwork, deepcopy(state), order)
            return state

    def _make_artwork(self, state: dict, order: ArtworkOrder | ClipOrder):
        job = state["artwork"]
        charge = asset_charge(order)
        try:
            if isinstance(order, ClipOrder):
                with self.runtime.dispatch(job["id"], charge.step, 0, charge.kind):
                    clip = generate_clip(self.store.path.parent, state["id"], order)
                state.setdefault("asset_clips", []).append({**order.model_dump(), **clip, "clip_id": job["id"]})
                job.update(status="success", detail="候选片段已保存到素材画布，现有分镜、参考帧和视频未改动。")
                return
            with self.runtime.dispatch(job["id"], charge.step, 0, charge.kind):
                key = generate_artwork(self.store.path.parent, state["id"], order)
            # Keep candidates separate from locked inputs. Adopting one is an
            # ordinary versioned card edit subject to shot and reference limits.
            state.setdefault("artwork_candidates", []).append({
                "card_id": order.card_id, "version": order.version, "key": key, "view": order.view,
                "prompt": order.prompt, "model": order.model, "source_label": order.source_label,
                "references": order.references, "inputs": [entry.model_dump() for entry in order.inputs],
            })
            job.update(status="success", detail="候选图已保存。采用并保存素材卡后才会参与制作。")
        except Exception as exc:
            detail = str(exc)[:300] if isinstance(exc, ValueError) else "素材任务未完成，请核对供应商记录。"
            job.update(status="failed", detail=detail + " 未自动重试。")
        finally:
            with self._lock:
                try:
                    label = "素材任务完成" if job["status"] == "success" else "素材任务失败"
                    self.store.save(state, f"{label} · {job['name']}", finish=True,
                                    completed=(charge.step, 0) if job["status"] == "success" else None)
                finally:
                    self._active.pop(state["id"], None)

    def start(self, project: str, plan: Plan, confirmation: str = "", *, auto_grant=None):
        with self._lock:
            state = self.writable(project, plan.revision)
            estimate = self.preview(state, plan)
            granted_at = auto_delivery.verify_dispatch(state, plan, estimate, auto_grant) if auto_grant else None
            waiting = bool(estimate["goal"] and estimate["goal"]["blockers"])
            if estimate["errors"] or not (estimate["scopes"] or plan.changes or plan.configure_frames or waiting):
                raise ValueError("；".join(estimate["errors"]) or "请先选择步骤")
            if estimate["real_media"]:
                verify_preview(project, plan, confirmation, estimate["video_plan"])
            goal, limits = goal_budget(state, plan, estimate["video_plan"])
            waiting_delivery = goals.interrupted_by_debug(state, plan, estimate)
            previous_scope = (state["run"] or {}).get("local_scope") if plan.resume_id else None
            retained = (state["run"] or {}).get("retained_candidates", {}) if plan.resume_id else {}
            apply_settings(state, plan)
            if plan.message:
                state["history"] += [{"role": "user", "content": plan.message},
                                     {"role": "assistant", "content": plan.reply}]
            if plan.configure_frames:
                after_edit(state)
                if state["run"]:
                    state["run"]["plan"]["settings"] = plan.settings.model_dump()
                return self.store.save(state, "调整参考帧设置")
            if not estimate["scopes"] and not waiting:
                if waiting_delivery:
                    return self.store.save(state, "导演修改台词或字幕 · 保留交付任务")
                state.pop("director_task", None)
                state["run"] = dict(id=uuid4().hex, status="success", active=[], pending=[],
                                    plan=plan.model_dump(), detail=f"已保存 {len(plan.changes)} 处分镜修改")
                return self.store.save(state, "导演修改分镜")
            job_id = uuid4().hex
            remaining = {**estimate["scopes"], **estimate["after_pause"]}
            state["run"] = dict(id=job_id, goal_id=goal or job_id, ceilings=limits, status="running",
                                real_media=estimate["real_media"],
                                active=[], pending=list(remaining),
                                manifest_gaps=(estimate["goal"] or {}).get("manifest_gaps", []),
                                remaining=deepcopy(remaining), frame_plan=estimate["frame_plan"],
                                video_plan=estimate["video_plan"],
                                plan=plan.model_dump(), detail="任务已提交")
            if estimate.get("supplied"):
                state["run"]["supplied"] = estimate["supplied"]
            if estimate["held"]:
                state["run"]["held"] = estimate["held"]
            if retained:
                retained_scope = set(remaining.get("generate_ref_images", [])) | set(estimate["held"].get("generate_ref_images", []))
                state["run"]["retained_candidates"] = {
                    i: candidate for i, candidate in retained.items() if int(i) in retained_scope
                }
            if not plan.goal:
                state["run"]["local_scope"] = previous_scope or {
                    k: sorted(set(scopes) | set(estimate["reused"].get(k, [])))
                    for k, scopes in remaining.items()
                }
            goals.begin(state, state["run"], plan, estimate)
            if granted_at is not None:
                state["director_task"]["attempts"][-1]["auto_delivery_revision"] = granted_at
            if waiting_delivery:
                state["run"]["return_to"] = waiting_delivery
            if not estimate["scopes"]:
                if plan.resume_scenes:
                    raise ValueError("所选镜头暂无可执行步骤，请先补齐输入或核对待办")
                goals.wait_for_inputs(state)
                return self.store.save(state, "导演等待素材")
            state = self.store.save(state, "就绪后自动交付 · 本地 MP4" if auto_grant else "启动任务", dispatch=dict(
                job=job_id, charges=plan_charges(plan, estimate), goal=goal or job_id, ceilings=limits))
            event = self._active[project] = Event()
            self._submit(self._workers, job_id, self._run, deepcopy(state), plan, estimate["scopes"], event)
            return state

    def _run(self, state, plan, scopes, stop):
        run = state["run"]
        pending = run["pending"]
        key = pending[0]
        models = execution_models(plan, scopes)
        videos = run["video_plan"]["items"]
        per_shot = {k for k, enabled in (("generate_ref_images", plan.real_images),
                                         ("video_generation", plan.real_video),
                                         ("voiceover", plan.local_speech)) if enabled}
        futures = {}
        failures = {}
        halted = Event()
        review_pause = ""
        try:
            while pending or futures:
                if not stop.is_set() and self.runtime.interrupted(run["id"]):
                    stop.set()
                batch = [] if stop.is_set() or failures or review_pause else _ready_steps(run, plan)
                if any(k not in scopes for k in batch):
                    # A review may remove a planned breakpoint. Never cross it
                    # into work that was not priced or authorized this round.
                    if plan.pause_after:
                        break
                    raise ValueError("待调度步骤超出本轮执行范围，请重新预览")
                if batch:
                    # Billable work and local synthesis are committed one shot at a time.
                    assigned = {k: run["remaining"][k][:1] if k in per_shot else run["remaining"][k] for k in batch}
                    for key, ids in assigned.items():
                        if validate_inputs(state, key, ids, manifest_gaps=run["manifest_gaps"]):
                            failures[key] = "缺少必要的上游产物"
                    if failures:
                        halted.set()
                        batch = []
                if plan.real_video and "video_generation" in batch:
                    actual = {s["scene_index"]: s["duration"] for s in state["outputs"]["storyboard"]}
                    if any(actual.get(v["scene_index"]) != v["duration"] for v in videos):
                        run.update(status="paused", active=[], edited=True,
                                   detail="分镜时长与预估不同，已在提交视频前暂停。请继续并核对更新后的费用。")
                        return
                if "video_generation" in batch and plan.goal and plan.goal.require_frame_review:
                    waiting = goals.pending_frames(state, assigned["video_generation"], root=self.store.path.parent)
                    if waiting:
                        run.update(status="paused", active=[], edited=True,
                                   detail="参考帧或审阅依据已变化，视频未提交。请重新核对第 " + "、".join(map(str, waiting)) + " 镜")
                        return
                if batch:
                    run["active"].extend(batch)
                    # A worker can die after a request is accepted but before
                    # logging a result. Save its input identity before dispatch.
                    for step, ids in assigned.items():
                        if step in per_shot and step in {"generate_ref_images", "video_generation"}:
                            run.setdefault("dispatched_inputs", {}).setdefault(step, {})[str(ids[0])] = (
                                media_input_context(state, step, ids[0]))
                    delegated = goals.delegate(state, assigned)
                    state = self.store.save(state, "调度 " + "、".join(BY_ID[k].agent for k in batch))
                    inputs = project_inputs(state, run, self.store.path.parent)
                    for key, ids in assigned.items():
                        job = _Assignment(key, ids, state["revision"], experiments.provenance(key, inputs, ids),
                                          delegated.get(key))
                        pool = self._tools[goals.resource(key)]
                        future = pool.submit(_run_tool, key, plan, inputs, ids, job.calls, self.runtime, run["id"], halted)
                        futures[future] = job
                if not futures:
                    if failures or stop.is_set() or review_pause:
                        break
                    raise ValueError("执行计划无法推进")
                # Commit whichever tool finished first. A blocked resource must
                # not hide a completed sibling from the next recovery snapshot.
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    job = futures.pop(future)
                    key, ids = job.node, job.ids
                    run["active"].remove(key)
                    log = dict(node=key, agent=BY_ID[key].agent, run_id=run["id"], scope=ids,
                               input_revision=job.revision, revision=state["revision"] + 1,
                               model=models.get(key, ""), provenance=job.provenance)
                    if run.get("return_to"):
                        log["parent_run_id"] = run["return_to"]["run"]["id"]
                    failed = False
                    if key == "video_generation" and plan.real_video:
                        log["model"] = describe([v for v in videos if v["scene_index"] in ids])
                    try:
                        result, detail, duration = future.result()
                        merge_output(state, key, result, ids)
                        if key in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard"}:
                            source = "model" if plan.use_llm else "local"
                            origins = state.setdefault("origins", {})
                            if (key == "storyboard" and len(ids) < plan.settings.scene_count
                                    and origins.get(key) != source):
                                source = "mixed"
                            origins[key] = source
                    except DispatchPaused as exc:
                        if job.delegation:
                            job.delegation.update(status="paused", detail=str(exc))
                        stop.set()
                        continue
                    except Exception as exc:
                        failed = True
                        if isinstance(exc, IncompleteImagePair):
                            log["recovered_image"] = exc.first
                        if isinstance(exc, SpeechTooLong):
                            log["speech_timing"] = speech_repair.measure(state, exc)
                        duration = round((perf_counter() - job.started) * 1000, 1)
                        detail = str(exc)[:300] if isinstance(exc, ValueError) else f"{type(exc).__name__}，请检查模型和输入"
                        if not (isinstance(exc, ClipIntegrityError) and goals.reopen_changed_clips(state, exc.issues)):
                            failures[key] = detail
                    else:
                        run["remaining"][key] = sorted(set(run["remaining"][key]) - set(ids))
                        if not run["remaining"][key]:
                            pending.remove(key)
                        stop_reason = goals.review_output(
                            state, key, ids, clear_result, invalidate,
                            can_replan=not (stop.is_set() or plan.pause_after == key or review_pause or failures))
                        review_pause = review_pause or stop_reason
                    if failures or review_pause:
                        halted.set()
                    log.update(duration_ms=duration, detail=detail, status="failed" if failed else "success")
                    if job.calls:
                        log["calls"] = job.calls
                    if job.delegation:
                        log["delegation_id"] = job.delegation["id"]
                        job.delegation.update(status=log["status"], revision=log["revision"], duration_ms=duration,
                                              detail=detail, calls=job.calls)
                        state["director_task"]["checks"] = goals.progress(state)
                    state["logs"] = [*state["logs"][-199:], log]
                    paid_step = (key == "video_generation" and plan.real_video or
                                 key == "generate_ref_images" and plan.real_images)
                    state = self.store.save(state, BY_ID[key].label + ("失败" if failed else ""),
                                            completed=(key, ids[0]) if paid_step and not failed else None)
                if plan.pause_after in batch and plan.pause_after not in pending:
                    break
            if failures:
                detail = "；".join(f"{BY_ID[k].label}失败 · {v}" for k, v in failures.items())
                run.update(status="failed", active=list(failures), detail=detail)
                return
            if review_pause:
                run.update(status="paused", active=[], detail=review_pause)
                return
            if pending:
                detail = "已在节点间暂停，保留完成的结果"
                if plan.pause_after and plan.pause_after not in pending:
                    label = BY_ID[plan.pause_after].label
                    detail = f"已在「{label}」后暂停，剩余 {len(pending)} 步"
                run.update(status="paused", active=[], detail=detail)
            else:
                paid = sum(run["frame_plan"][i]["count"] for i in scopes.get("generate_ref_images", [])) if plan.real_images else 0
                clips = len(scopes.get("video_generation", [])) if plan.real_video else 0
                result = f"真实产物 {paid} 张图、{clips} 段视频" if paid or clips else "真实媒体调用 0 次"
                run.update(status="success", active=[], detail=f"完成 {len(scopes)} 个步骤 · {result}")
        except Exception as exc:
            detail = str(exc)[:300] if isinstance(exc, ValueError) else f"{type(exc).__name__}，请检查模型和输入"
            run.update(status="failed", active=[key], detail=BY_ID[key].label + "失败 · " + detail)
            state["logs"].append(dict(node=key, agent=BY_ID[key].agent, duration_ms=0, detail=detail,
                                      status="failed", run_id=run["id"]))
        finally:
            halted.set()
            with self._lock:
                try:
                    uncertain = False
                    if run["status"] == "failed" and (plan.real_video or plan.real_images):
                        uncertain = self.runtime.unsettled(run["id"])
                    goals.finish(state, self.store.path.parent, uncertain)
                    goals.return_from_debug(state, self.store.path.parent)
                    self.store.save(state, run["detail"], finish=True)
                finally:
                    self._active.pop(state["id"], None)
