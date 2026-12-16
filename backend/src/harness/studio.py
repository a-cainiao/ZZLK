"""A scoped tool scheduler. Planning and actual dispatch share the same dependency checks."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event, Lock
from time import perf_counter
from uuid import uuid4

from pydantic import TypeAdapter

from agents.specialist import invoke as _invoke, tool_context
from graphs.state import StoryboardScene
from graphs.studio import BY_ID, DEPS, DOWNSTREAM, Plan
from services.media_policy import IncompleteImagePair
from services.seedance import VideoDefaults, shot_spec
from services.video_cost import describe, video_plan
from services.asset_matching import preferred_assets
from services.shot_design import (
    PAIR, assignment, binding_preview, chosen_elements, element_catalog, frame_decision, planned_frames,
    verify_bindings,
)
from services.studio_artwork import ArtworkOrder, ArtworkRequest, generate_artwork, prepare_artwork
from services.asset_video import ClipOrder, ClipRequest, generate_clip, prepare_clip
from services.studio_assets import ShotAssets, selected_cards
from services.studio_generation import media_capabilities, sign_preview, validate_generation, verify_preview, verify_signature
from services.studio_models import execution_models, max_text_requests, rack
from services.studio_store import Conflict, StudioStore
from services.studio_usage import capture_calls


def _run_tool(key, plan, inputs, ids, calls):
    with capture_calls(calls):
        return _invoke(key, plan, inputs, ids)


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


def validate_inputs(state, key, ids):
    missing = []
    for dep in DEPS[key]:
        need = expected(dep, state["settings"]["scene_count"], [] if ids == [0] else ids)
        gap = set(need) - set(state["valid"].get(dep, []))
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
        state["origins"] = {}
        state["locks"] = {}
        state.pop("retained_first", None)
    if any(new_settings[k] != previous.get(k, "") for k in ("music_key", "music_name")):
        raise ValueError("请在镜头素材中上传或替换本项目的背景音乐")
    if (previous["voiceover"] != new_settings["voiceover"] or
            previous.get("audio_mode", "narration" if previous["voiceover"] else "source") != new_settings["audio_mode"]):
        state["valid"]["voiceover"] = []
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
    ids = set(state["valid"].get(key, []))
    source = {"voiceover": (plan.local_speech, "audio_url", "studio-speech://"),
              "generate_ref_images": (plan.real_images, "first_frame_url", "studio-reference://"),
              "video_generation": (plan.real_video, "video_url", "studio-clip://")}.get(key)
    if source and source[0]:
        ids = {s["scene_index"] for s in state["outputs"].get(key, [])
               if s["scene_index"] in ids and (s.get(source[1]) or "").startswith(source[2])}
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


def preview(state, plan: Plan):
    if plan.revision != state["revision"]:
        raise Conflict("项目版本已变更，请重新预览")
    check = deepcopy(state)
    if plan.source_assets:
        selected_cards(state["assets"], plan.source_assets)
    apply_settings(check, plan)
    available_first = set(check["valid"].get("generate_ref_images", [])) | set(check.get("retained_first", []))
    scopes, errors, reused = {}, [], {}
    remaining = {}
    if plan.resume_id:
        run = state["run"]
        if not run or run["id"] != plan.resume_id or run["status"] not in {"failed", "paused"}:
            raise Conflict("该检查点已更新，请重新选择继续")
        remaining = run.get("remaining", {})
    count = plan.settings.scene_count
    defaults = rack.video_defaults() if "video_generation" in plan.nodes else VideoDefaults()
    required = _required_scopes(check, plan, defaults)
    for key in plan.nodes:
        ids = required[key]
        if not ids:
            continue
        # Initial shot design is a single coherent list with a total duration constraint.
        new_bindings = (key == "asset_binding" and not check["outputs"].get("generate_ref_images")
                        and not check["outputs"].get("video_generation"))
        if (key == "storyboard" and not check["valid"].get(key)) or (new_bindings and not check["outputs"].get(key)):
            ids = indexes(count)
        if key in remaining:
            ids = sorted(set(ids).intersection(remaining[key]))
        if plan.reuse_valid:
            saved = sorted(set(ids).intersection(_reusable(check, plan, key, defaults)))
            if saved:
                reused[key] = saved
                ids = sorted(set(ids) - set(saved))
        if not ids:
            continue
        protected(check, key, ids)
        scopes[key] = ids
        missing = validate_inputs(check, key, ids)
        if missing:
            errors.append(f"{BY_ID[key].label}需要先完成" + "、".join(missing))
        invalidate(check, key, ids)
        check["valid"][key] = sorted(set(check["valid"].get(key, [])) | set(ids))
    if plan.export_mode != "mock":
        if "video_integration" not in scopes:
            errors.append("请选择实际执行成片合成，不要复用已有清单")
        clips = state["outputs"].get("video_generation", [])
        local = {s["scene_index"] for s in clips if s.get("video_url", "").startswith("studio-clip://")
                 and s["scene_index"] in check["valid"].get("video_generation", [])}
        if plan.real_video:
            local.update(scopes.get("video_generation", []))
        if ("video_generation" in scopes and not plan.real_video) or local != set(indexes(count)):
            errors.append("本地导出需要所有镜头都使用实际视频。请导入片段或先选择剪辑清单")
        if plan.export_mode == "narration" and not plan.settings.voiceover:
            errors.append("请先在项目参数中开启旁白配音")
        if (plan.settings.audio_mode in {"music", "silent"} or plan.export_mode in {"music", "silent"}) and (
                plan.export_mode != plan.settings.audio_mode):
            errors.append("导出选项与项目声音模式不一致，请重新选择")
        if plan.export_mode == "music" and not plan.settings.music_key:
            errors.append("请先在「镜头素材」导入背景音乐，导出时将替换所有片段原声")
    if plan.pause_after and plan.pause_after not in scopes:
        errors.append("断点已被复用，请选择实际执行的步骤")
    if (plan.local_speech and "voiceover" in scopes and "storyboard" not in scopes
            and not any(r["dialogue_or_voiceover"].strip() for r in check["outputs"].get("storyboard", [])
                        if r["scene_index"] in scopes["voiceover"])):
        errors.append("当前范围内没有可试听的台词或旁白")
    invalidated = {}
    for key, valid in state["valid"].items():
        removed = set(valid) - set(check["valid"].get(key, []))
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
    images, videos, image_requests = validate_generation(plan, check, scopes, errors, frame_plan)
    video = video_plan(plan, check, scopes, frame_plan, defaults)
    models = execution_models(plan, scopes)
    if plan.real_video:
        errors.extend(video["issues"])
        if video["items"]:
            models["video_generation"] = describe(video["items"])
    paid = plan.real_images or plan.real_video
    return dict(plan=plan, scopes=scopes, reused=reused, errors=errors, invalidated=invalidated, frame_plan=frame_plan,
                binding_plan=binding_plan,
                replaced={key: ids for key, ids in replaced.items() if ids},
                images=images, videos=videos, image_requests=image_requests,
                real_media=paid, models=models, video_plan=video,
                models_revision=rack.revision, max_text_requests=max_text_requests(plan, scopes),
                confirmation=sign_preview(state["id"], plan, video if plan.real_video else None) if paid and not errors else "")


def _record_takes(state, result, previous):
    """Keep earlier media keys, never duplicate video files or provider URLs.

    The adopted version lives in outputs so the existing timeline stays authoritative.
    Explicitly re-adopting a version swaps it with the current take.
    """
    archive = state.setdefault("video_versions", [])
    for row in result:
        i = row["scene_index"]
        current = previous.get(i)
        if current:
            current.setdefault("version_id", uuid4().hex)
            current.setdefault("version_number", 1)
            archive.append(current)
        if row.get("version_id"):
            archive[:] = [v for v in archive if v["version_id"] != row["version_id"]]
        else:
            number = max((v["version_number"] for v in archive if v["scene_index"] == i), default=0) + 1
            row.update(version_id=uuid4().hex, version_number=number)


def merge_output(state, key, result, ids):
    protected(state, key, ids)
    if ids != [0]:
        if sorted(row["scene_index"] for row in result) != ids:
            raise ValueError("返回的镜头与执行范围不一致")
        combined = {row["scene_index"]: row for row in state["outputs"].get(key, [])}
        if key == "video_generation":
            _record_takes(state, result, combined)
        combined.update({row["scene_index"]: row for row in result})
        result = [combined[i] for i in sorted(combined)]
    if not result and key != "key_elements":
        raise ValueError("工具返回空产物")
    state["outputs"][key] = result
    if key == "generate_ref_images" and state.get("retained_first"):
        state["retained_first"] = sorted(set(state["retained_first"]) - set(ids))
    state["valid"][key] = sorted(set(state["valid"].get(key, [])) | set(ids))
    invalidate(state, key, ids)


def trace(store: StudioStore, project: str, revision: int):
    """Reconstruct one specialist's actual input and result from its immutable checkpoints."""
    after = store.get(project, revision)
    entry = next((row for row in after["logs"] if row.get("revision") == revision), None)
    if not entry:
        raise LookupError("此版本没有步骤记录")
    before = store.get(project, entry["input_revision"])
    key, ids = entry["node"], entry["scope"]
    plan = before["run"]["plan"]
    inputs = tool_context(key, {**before["outputs"], "_assets": before["assets"], "_memory": before["memory"],
                                "_frames": before["run"].get("frame_plan", {}),
                                "_videos": before["run"].get("video_plan", {}).get("items", [])}, ids)
    if "_assets" in inputs:
        # Match the writer's effective selection even when the full library
        # contains other characters or unused costumes.
        from tools.production import Task
        task_plan = Plan.model_validate(plan).model_copy(update={"nodes": [key]})
        inputs = Task(task_plan, inputs, ids).inputs

    def extract(state):
        output = state["outputs"].get(key)
        if ids == [0] or not output:
            return output
        return [r for r in output if r["scene_index"] in ids]

    return dict(entry=entry, inputs=inputs, settings=before["settings"], instruction=plan["instruction"],
                source_assets=plan.get("source_assets", []),
                use_llm=plan["use_llm"], before=extract(before),
                after=extract(after) if entry["status"] == "success" else None)


def after_edit(state: dict, override: str = "", scene: int | None = None):
    """Keep a paused debug plan. A manual replacement satisfies its pending task."""
    run = state.get("run")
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
    if not run["pending"]:
        state["run"] = None
        return
    run.update(status="paused", active=[], edited=True, detail="已保存手动修改，可预览剩余步骤")


def edit(state, key, value):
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
                    state["valid"][audio] = sorted(set(state["valid"].get(audio, [])) - set(affected))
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
    after_edit(state, key if key in {"outline_gen", "story_gen"} else "")
    return state


class Harness:
    def __init__(self, store: StudioStore):
        self.store = store
        self._workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="director")
        self._tools = ThreadPoolExecutor(max_workers=4, thread_name_prefix="specialist")
        self._lock = Lock()
        self._active: dict[str, Event] = {}

    def get(self, project: str):
        state = self.store.get(project)
        run = state["run"]
        if run and run["status"] == "running" and project not in self._active:
            run.update(status="paused", active=[], detail="进程中断，可从最近的检查点继续")
        job = state.get("artwork")
        if job and job["status"] == "running" and project not in self._active:
            job.update(status="failed", detail="上次素材任务中断，可能已经计费。请先核对供应商记录。")
        return state

    def writable(self, project, revision):
        state = self.get(project)
        if project in self._active or state["revision"] != revision:
            raise Conflict("项目运行中或版本已更新，请刷新后再试")
        return state

    def cancel(self, project):
        with self._lock:
            event = self._active.get(project)
            if event:
                event.set()
        return {"requested": bool(event)}

    def configure_models(self, update):
        with self._lock:
            if self._active:
                raise Conflict("有项目正在运行，请在暂停或完成后修改模型设置。")
            return rack.save(update)

    def start_artwork(self, project: str, request: ArtworkRequest | ClipRequest, confirmation: str):
        """Reserve one project revision before submitting one library candidate. Never auto-retry."""
        with self._lock:
            state = self.writable(project, request.revision)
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
            state["artwork"] = dict(job, status="running", model=order.model)
            state = self.store.save(state, f"提交素材任务 · {job['name']}")
            self._active[project] = Event()
            self._tools.submit(self._make_artwork, deepcopy(state), order)
            return state

    def _make_artwork(self, state: dict, order: ArtworkOrder | ClipOrder):
        job = state["artwork"]
        try:
            if isinstance(order, ClipOrder):
                clip = generate_clip(self.store.path.parent, state["id"], order)
                state.setdefault("asset_clips", []).append({**order.model_dump(), **clip})
                job.update(status="success", detail="候选片段已保存到素材画布，现有分镜、参考帧和视频未改动。")
                return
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
                    self.store.save(state, f"{label} · {job['name']}")
                finally:
                    self._active.pop(state["id"], None)

    def start(self, project: str, plan: Plan, confirmation: str = ""):
        with self._lock:
            state = self.writable(project, plan.revision)
            estimate = preview(state, plan)
            if estimate["errors"] or not (estimate["scopes"] or plan.changes or plan.configure_frames):
                raise ValueError("；".join(estimate["errors"]) or "请先选择步骤")
            verify_preview(project, plan, confirmation, estimate["video_plan"])
            apply_settings(state, plan)
            if plan.message:
                state["history"] += [{"role": "user", "content": plan.message},
                                     {"role": "assistant", "content": plan.reply}]
            if plan.configure_frames:
                after_edit(state)
                if state["run"]:
                    state["run"]["plan"]["settings"] = plan.settings.model_dump()
                return self.store.save(state, "调整参考帧设置")
            if not estimate["scopes"]:
                state["run"] = dict(id=uuid4().hex, status="success", active=[], pending=[],
                                    plan=plan.model_dump(), detail=f"已保存 {len(plan.changes)} 处分镜修改")
                return self.store.save(state, "导演修改分镜")
            state["run"] = dict(id=uuid4().hex, status="running", active=[], pending=list(estimate["scopes"]),
                                remaining=deepcopy(estimate["scopes"]), frame_plan=estimate["frame_plan"],
                                video_plan=estimate["video_plan"],
                                plan=plan.model_dump(), detail="任务已提交")
            state = self.store.save(state, "启动任务")
            event = self._active[project] = Event()
            self._workers.submit(self._run, deepcopy(state), plan, estimate["scopes"], event)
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
        try:
            while pending and not stop.is_set():
                ready = [n for n in pending if not set(DEPS[n]).intersection(pending)][:2]
                # Never dispatch an independent branch past a user breakpoint.
                batch = pending[:1] if plan.pause_after else ready
                if not batch:
                    raise ValueError("执行计划无法推进")
                # Expensive or local synthesis work is committed one shot at a time.
                # A failed later shot must not erase the result of a successful request.
                assigned = {k: run["remaining"][k][:1] if k in per_shot else run["remaining"][k] for k in batch}
                for key in batch:
                    if validate_inputs(state, key, assigned[key]):
                        raise ValueError("缺少必要的上游产物")
                if plan.real_video and "video_generation" in batch:
                    actual = {s["scene_index"]: s["duration"] for s in state["outputs"]["storyboard"]}
                    if any(actual.get(v["scene_index"]) != v["duration"] for v in videos):
                        run.update(status="paused", active=[], edited=True,
                                   detail="分镜时长与预估不同，已在提交视频前暂停。请继续并核对更新后的费用。")
                        return
                run["active"] = batch
                state = self.store.save(state, "调度 " + "、".join(BY_ID[k].agent for k in batch))
                input_revision = state["revision"]
                started = perf_counter()
                calls = {key: [] for key in batch}
                futures = {key: self._tools.submit(_run_tool, key, plan,
                           {**state["outputs"], "_assets": state.get("assets", []), "_memory": state.get("memory", []),
                            "_frames": run["frame_plan"], "_videos": videos,
                            "_project": (self.store.path.parent, state["id"])},
                           assigned[key], calls[key])
                           for key in batch}
                failures = {}
                # Drain every dispatched tool before releasing this project's lock. A
                # successful sibling is checkpointed and won't be rerun after a failure.
                for key, future in futures.items():
                    log = dict(node=key, agent=BY_ID[key].agent, run_id=run["id"], scope=assigned[key],
                               input_revision=input_revision, revision=state["revision"] + 1,
                               model=models.get(key, ""))
                    if key == "video_generation" and plan.real_video:
                        log["model"] = describe([v for v in videos if v["scene_index"] in assigned[key]])
                    try:
                        result, detail, duration = future.result()
                        merge_output(state, key, result, assigned[key])
                        if key in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard"}:
                            source = "model" if plan.use_llm else "local"
                            origins = state.setdefault("origins", {})
                            if (key == "storyboard" and len(assigned[key]) < plan.settings.scene_count
                                    and origins.get(key) != source):
                                source = "mixed"
                            origins[key] = source
                    except Exception as exc:
                        if isinstance(exc, IncompleteImagePair):
                            log["recovered_image"] = exc.first
                        duration = round((perf_counter() - started) * 1000, 1)
                        detail = str(exc)[:300] if isinstance(exc, ValueError) else f"{type(exc).__name__}，请检查模型和输入"
                        failures[key] = detail
                    else:
                        run["remaining"][key] = sorted(set(run["remaining"][key]) - set(assigned[key]))
                        if not run["remaining"][key]:
                            pending.remove(key)
                    run["active"] = [n for n in run["active"] if n != key]
                    log.update(duration_ms=duration, detail=detail, status="failed" if key in failures else "success")
                    if calls[key]:
                        log["calls"] = calls[key]
                    state["logs"] = [*state["logs"][-199:], log]
                    state = self.store.save(state, BY_ID[key].label + ("失败" if key in failures else ""))
                if failures:
                    detail = "；".join(f"{BY_ID[k].label}失败 · {v}" for k, v in failures.items())
                    run.update(status="failed", active=list(failures), detail=detail)
                    return
                if plan.pause_after in batch and plan.pause_after not in pending:
                    break
            if pending:
                run.update(status="paused", active=[], detail="已在节点间暂停，保留完成的结果")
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
            with self._lock:
                try:
                    self.store.save(state, run["detail"])
                finally:
                    self._active.pop(state["id"], None)
