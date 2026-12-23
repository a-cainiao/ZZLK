"""Goal constraints, specialist delegation, and bounded cross-step review."""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from agents import speech_repair
from agents.finishing import pending_export_mode
from graphs.studio import BY_ID, DEPS, DOWNSTREAM, DirectorGoal, Plan, ShotChange
from harness.continuation import rejoin
from services.project_media import SELECTED_VOICES, missing_speech, music_issue, recorded_media_available
from services.shot_design import assignments
from services.studio_assets import read_reference
from services.studio_choices import available_clip, intact_clip
from services.studio_delivery import archive_issue, delivery_issue
from services.studio_edit import film_shots, inspection_issue, review_covers, timeline_issue
from services.studio_review import narration_review, voice_overruns
from services.studio_runtime import Conflict, fingerprint

LABELS = {"mp4": "本地 MP4", "manifest": "剪辑清单", "audition": "旁白试听", "steps": "所选步骤"}
# Only deterministic, free tools can run again without a new confirmation.
AUTO_REPAIR = {"asset_binding", "quality_check", "subtitles", "timeline", "asset_management"}
DELIVERY_SCENE_STEPS = {"quality_check", "voiceover", "subtitles"}
LOCAL_POST_STEPS = DELIVERY_SCENE_STEPS | {"timeline", "video_integration"}
PREPARATION = set(DEPS) - LOCAL_POST_STEPS - {"asset_management"}


def resource(key):
    if key in {"brief", "outline_gen", "story_gen", "storyboard", "key_elements"}:
        return "text"
    return {"generate_ref_images": "image", "video_generation": "video",
            "voiceover": "speech", "video_integration": "export"}.get(key, "local")


def asset_budget(state):
    """Share spending with a suspended production, never its dispatch permission."""
    run = state.get("run") or {}
    task = state.get("director_task") or {}
    goal = run.get("goal_id")
    if (not goal or run.get("status") not in {"paused", "failed"} or not run.get("pending")
            or task and task["id"] != goal):
        return None, {}
    return goal, run.get("ceilings", task.get("limits", {}))


def validate_continuation(state, plan):
    run = state.get("run") or {}
    if not plan.resume_id or plan.resume_id != run.get("id"):
        return
    previous = run["plan"]
    task = state.get("director_task") or {}
    if (set(plan.nodes) - set(run["pending"]) or plan.changes or
            (plan.goal and set(plan.nodes) != set(run["pending"])) or
            (plan.goal and plan.goal_limits.model_dump(exclude_none=True) !=
             {k: v for k, v in previous.get("goal_limits", {}).items() if v is not None}) or
            (DirectorGoal.model_validate(previous["goal"]) if previous.get("goal") else None) != plan.goal
            or any(getattr(plan, key) and not previous.get(key) for key in ("use_llm", "real_images", "real_video"))
            or plan.local_speech and not (previous.get("local_speech") or task.get("boundaries", {}).get("local_speech"))
            or plan.settings.model_dump(mode="json") !=
            type(plan.settings).model_validate(previous["settings"]).model_dump(mode="json")
            or plan.scene_indexes != previous.get("scene_indexes", [])
            or plan.export_mode not in ("mock", pending_export_mode(state))):
        raise Conflict("继续任务不能扩大已授权范围或修改交付约束，请重新规划")
    if plan.goal and plan.goal.deliverable == "mp4" and "video_integration" in plan.nodes and plan.export_mode == "mock":
        raise Conflict("不能把 MP4 目标改为模拟清单")
    if task.get("delivery_shots") and set(film_shots(state)) - set(task["delivery_shots"]):
        raise Conflict("剪辑增加了原计划之外的镜头，请按当前剪辑重新预览交付")


def manifest_gaps(check, plan, root):
    """Only an explicitly local manifest may keep time for a missing video."""
    if not plan.goal or not plan.goal.allow_gaps:
        return []
    available = {row["scene_index"] for row in check["outputs"].get("video_generation", [])
                 if row["scene_index"] in check["valid"].get("video_generation", [])
                 and (row["video_url"].startswith("mock://") or intact_clip(root, check["id"], row))}
    return sorted(set(film_shots(check)) - available)


def pending_frames(state, ids, *, replacing=(), root=None):
    """A structural placeholder can never satisfy an explicit visual approval."""
    approved = set()
    needed = set(ids) - set(replacing)
    for row in state["outputs"].get("generate_ref_images", []):
        i = row["scene_index"]
        review = row.get("review") or {}
        if i not in needed or i not in state["valid"].get("generate_ref_images", []) or review.get("verdict") != "approved":
            continue
        urls = [row["first_frame_url"]] + ([row["last_frame_url"]] if row.get("last_frame_url") else [])
        if not all(url and url.startswith("studio-reference://") for url in urls):
            continue
        keys = [url.removeprefix("studio-reference://") for url in urls]
        if review.get("hashes") != [key.split(".")[0] for key in keys]:
            continue
        if root:
            try:
                for key in keys:
                    read_reference(root, state["id"], key)
            except ValueError:
                continue
        approved.add(i)
    return sorted(set(ids) - approved)


def hold_for_frames(check, plan, ids, scopes, required, deferred, reasons, root):
    if not plan.goal or not plan.goal.require_frame_review:
        return False
    waiting = pending_frames(check, ids, replacing=scopes.get("generate_ref_images", []), root=root)
    if not waiting:
        return False
    reasons.append("等待第 " + "、".join(map(str, waiting)) + " 镜参考帧人工通过。请导入或准备实际参考图，模拟帧不能验收")
    deferred["video_generation"] = ids
    for key in DOWNSTREAM["video_generation"]:
        if required.get(key):
            deferred[key] = sorted(set(required[key]) | set(deferred.get(key, [])))
            required[key] = []
    return True


def _cut_fingerprint(state, mode, resolution, enhance):
    """Compare content, ignoring edit IDs, job IDs and repeated inspections."""
    edit = state.get("edit_decision") or {}
    out = state["outputs"]
    shots = {r["scene_index"]: r for r in out.get("storyboard", [])}
    clips = {r["scene_index"]: r for r in out.get("video_generation", [])}
    mix = edit.get("mix")
    music = state["settings"].get("music_key") if mode == "music" or mix and mix["music"] else None
    contents = []
    for cut in edit.get("cuts") or shots.values():
        i = cut["scene_index"]
        shot, clip = shots.get(i, {}), clips.get(i, {})
        text = shot.get("dialogue_or_voiceover", "") if state["settings"]["voiceover"] else ""
        approved = state.get("voice_approvals", {}).get(str(i), {})
        contents.append([
            i, clip.get("sha256") or clip.get("video_url"), float(cut.get("clip_in", clip.get("clip_in", 0))),
            float(cut["duration"]), cut.get("transition", "cut"), cut.get("muted", False),
            shot.get("caption") or text,
            [text, approved.get("sha256")] if mode == "narration" else None,
        ])
    return fingerprint([contents, mix, music, mode, resolution, enhance])


def review_delivery(state, verdict, note):
    """Keep a returned film on its original task and expose only local rework."""
    task, run = state.get("director_task"), state.get("run")
    if not task or task["deliverable"] != "mp4" or task["status"] not in {"completed", "rejected"}:
        return False
    revision = state["revision"] + 1
    task["acceptance"] = verdict
    task["checks"] = [row for row in task["checks"] if row["label"] != "成片人工验收"]
    if verdict != "clear":
        task["checks"].append(dict(label="成片人工验收", passed=verdict == "approved"))
    previous = task.pop("rework", None)
    if previous:
        for finding in task["findings"]:
            if finding["revision"] == previous["revision"] and finding["action"] == "revise":
                finding["resolved"] = revision
    linked = run and run.get("goal_id") == task["id"]
    if verdict == "rejected":
        detail = "成片已退回，请按意见修改后预览剩余步骤"
        task.update(status="rejected", detail=detail)
        if linked:
            plan = run["plan"]
            source = _cut_fingerprint(state, task.get("export_mode", plan["export_mode"]),
                                      plan["export_resolution"], plan["export_enhance"])
            task["rework"] = dict(revision=revision, source=source, note=note)
            task["findings"].append(dict(node="video_integration", revision=revision, scope=[0],
                                         detail="成片退回 · " + note, action="revise"))
            pending = [k for k in ("video_integration", "asset_management") if k in task["allowed_nodes"]]
            run.update(status="paused", pending=pending, remaining={k: [0] for k in pending},
                       active=[], edited=True, detail=detail)
    else:
        detail = "成片已人工验收" if verdict == "approved" else "成片待人工验收"
        task.update(status="completed", detail=detail)
        if linked and previous:
            run.update(status="success", pending=[], remaining={}, active=[], detail=detail)
    return True


def _failed_files(state):
    selected = set(film_shots(state)) & set(state["valid"].get("quality_check", []))
    return {r["scene_index"] for r in state["outputs"].get("quality_check", [])
            if r["scene_index"] in selected and r.get("file_status") == "failed"}


def _file_blocker(ids):
    return "第 " + "、".join(map(str, sorted(ids))) + " 镜文件检查失败，请复检、重新导入或采用可用片段"


def _voice_blockers(check, plan, required, root, all_ids):
    if plan.export_mode != "narration":
        return []
    recordings = {v["scene_index"] for v in check["outputs"].get("voiceover", [])
                  if v.get("source") in SELECTED_VOICES and v["scene_index"] in check["valid"].get("voiceover", [])
                  and v["scene_index"] in all_ids}
    review = plan.goal.require_voice_review
    if not (review or recordings or check.get("voice_approvals")):
        return []
    spoken, pending = narration_review(check, root)
    confirmed = set(spoken) - set(pending)
    if not plan.reuse_valid:
        confirmed.difference_update(required.get("voiceover", []), required.get("storyboard", []))
    reasons = []
    if overruns := voice_overruns(check, confirmed):
        reasons.append("第 " + "、".join(map(str, overruns)) + " 镜定版旁白超出片段时长，请先调整剪辑或重新配音")
    if not (recordings or review):
        return reasons
    if not review:
        pending = sorted(recordings.intersection(pending))
    changes = set(required.get("storyboard", []))
    if plan.reuse_valid:
        changes.difference_update(check["valid"].get("storyboard", []))
    elif review:
        pending = sorted(set(pending) | (set(spoken) & set(required.get("voiceover", []))))
    if changes or all_ids - set(check["valid"].get("storyboard", [])):
        reasons.append("等待分镜完成后逐镜确认旁白试听")
    elif not spoken:
        reasons.append("当前剪辑没有旁白，请先补充台词或改用无旁白交付")
    elif pending:
        reasons.append("等待第 " + "、".join(map(str, pending)) + " 镜旁白试听定版")
    return reasons


def hold_for_inputs(check, plan, required, root):
    """Allow independent sound work while waiting for actual footage."""
    if not plan.goal or plan.goal.deliverable != "mp4" or "video_integration" not in required:
        return {}, []
    all_ids = set(film_shots(check))
    # Existing bytes still have to go through QC. Never classify a modified
    # version as absent and implicitly schedule a new paid clip in its place.
    present = {}
    for row in check["outputs"].get("video_generation", []):
        i, url = row["scene_index"], row["video_url"]
        if (i in all_ids and i in check["valid"].get("video_generation", [])
                and available_clip(root, check["id"], url)):
            present[i] = row
    missing = all_ids - present.keys()
    reasons, deferred = [], {}
    returned = (check.get("director_task") or {}).get("rework")
    if (plan.resume_id and returned and returned["source"] == _cut_fingerprint(
            check, plan.export_mode, plan.export_resolution, plan.export_enhance)):
        reasons.append("退回后的成片内容尚未改变，请先调整剪辑、字幕、选片或声音。退回意见 · " + returned["note"])
    scheduled = set(required.get("video_generation", [])) & all_ids
    if not plan.real_video and "video_generation" in required:
        # MP4 goals consume real clips only. A fresh placeholder would overwrite
        # a usable original or make a missing shot appear complete.
        required["video_generation"] = []
        scheduled.clear()
    if plan.reuse_valid:
        scheduled -= present.keys()
    if plan.real_video:
        missing -= scheduled
    if missing:
        reasons.append("等待导入或采用第 " + "、".join(map(str, sorted(missing))) + " 镜原片")
    # A cached timeline may hide a missing source. Replacing it invalidates
    # its old QC, even when the backwards walk stopped at that timeline.
    recheck = set(missing)
    # A previous run may already have inspected this version. An unreadable
    # file blocks local delivery, not independent speech, captions or good shots.
    failed = set()
    if "quality_check" in required:
        failed = _failed_files(check).intersection(present) - scheduled
        if not plan.reuse_valid:
            failed.difference_update(required["quality_check"])
        if failed:
            reasons.append(_file_blocker(failed))
            recheck.update(failed)
    rejected = {i for i, row in present.items() if row.get("review", {}).get("verdict") == "rejected"}
    if plan.real_video:
        rejected -= scheduled
    if rejected:
        reasons.append("等待处理第 " + "、".join(map(str, sorted(rejected))) + " 镜的退回意见")
        recheck.update(rejected)
    if problem := music_issue(check, root):
        reasons.append(problem)
    reasons.extend(_voice_blockers(check, plan, required, root, all_ids))
    if plan.goal.require_review:
        cuts = (check.get("edit_decision") or {}).get("cuts", [])
        waiting = [i for i, row in present.items() if not review_covers(row, cuts)]
        if plan.real_video:
            waiting.extend(scheduled)
        waiting = set(waiting) - rejected - failed
        if waiting:
            reasons.append("等待人工审片通过第 " + "、".join(map(str, sorted(waiting))) + " 镜")
            recheck.update(waiting)
    if reasons:
        if recheck and "quality_check" in required:
            # Check available inputs immediately. Human review or new footage
            # will invalidate those specific reports before resumption.
            selected = set(plan.scene_indexes) or all_ids
            needed = recheck & selected
            if needed:
                deferred["quality_check"] = sorted(needed)
            required["quality_check"] = sorted(set(required["quality_check"]) - missing - failed)
        for key in ("timeline", "video_integration", "asset_management"):
            if key in required:
                deferred[key] = [0]
                required[key] = []
    return deferred, reasons


def reopen_changed_clips(state, issues):
    """Bind an export-time file failure to its shot, keeping other branches intact."""
    task = state.get("director_task")
    if (not task or task["deliverable"] != "mp4" or "timeline" not in task["allowed_nodes"]
            or not set(issues) <= set(_approved_scope(state, task, "quality_check"))):
        return False
    reports = {r["scene_index"]: r for r in state["outputs"].get("quality_check", [])}
    if not set(issues) <= reports.keys():
        return False
    for i, reason in issues.items():
        report = reports[i]
        report.update(file_status="failed", warnings=[reason], visual_check="文件变化，需重新审片",
                      checks=["导出前原片复核未通过"])
    for key in ("timeline", "video_integration", "asset_management"):
        state["valid"][key] = []
    # The timeline may already have been completed in an earlier attempt.
    task["deferred"]["timeline"] = [0]
    hold_failed_media(state, state["run"])
    return True


def hold_failed_media(state, run):
    """Delay only the delivery branch. Keep sound and other shots runnable."""
    task = state.get("director_task")
    if not task or task["deliverable"] != "mp4":
        return
    failed = sorted(_failed_files(state))
    if not failed:
        return
    reason = _file_blocker(failed)
    if reason not in task["blockers"]:
        task["blockers"].append(reason)
        task["findings"].append(dict(node="quality_check", scope=failed, revision=state["revision"] + 1,
                                     detail=reason, action="pause"))
    if "quality_check" in task["allowed_nodes"]:
        task["deferred"]["quality_check"] = sorted(set(task["deferred"].get("quality_check", [])) | set(failed))
    for key in ("timeline", "video_integration", "asset_management"):
        if key in run["pending"]:
            task["deferred"][key] = run["remaining"].pop(key)
            run["pending"].remove(key)


def describe_goal(plan, scopes, reused, deferred, reasons, gaps):
    if not plan.goal:
        return None
    criteria = [f"{BY_ID[k].label}产物有效" for k in plan.nodes
                if not any(n in plan.nodes for n in DOWNSTREAM[k])]
    if plan.goal.require_frame_review:
        criteria.append("制作视频前逐镜确认实际参考帧")
    if plan.goal.deliverable == "mp4":
        criteria += ["真实片段齐备", "MP4 文件通过导出检查"]
        if plan.goal.require_review:
            criteria.append("各镜人工审片通过")
        if plan.goal.require_voice_review:
            criteria.append("剪辑内有台词的镜头均已确认旁白 WAV")
    elif plan.goal.deliverable == "audition":
        criteria.append("所选有台词的镜头均有本地 WAV")
    elif plan.goal.deliverable == "manifest":
        criteria.append("输出含来源的剪辑清单，不导出 MP4")
    return dict(**plan.goal.model_dump(), label=LABELS[plan.goal.deliverable], criteria=criteria,
                scopes=scopes, reused=reused, deferred=deferred, blockers=reasons, manifest_gaps=gaps)


def begin(state, run, plan, estimate):
    if not plan.goal:
        state.pop("director_task", None)
        return
    task = state.get("director_task") or {}
    if task.get("id") != run["goal_id"]:
        authorized = {}
        for scopes in (estimate["scopes"], estimate.get("after_pause", {}), estimate["reused"], estimate["goal"]["deferred"]):
            for key, ids in scopes.items():
                authorized[key] = sorted(set(authorized.get(key, [])) | set(ids))
        if plan.goal.deliverable == "mp4":
            # These may be hidden under a previously valid timeline. A manual
            # change can require rechecking them, but never a new paid shot.
            included = set(film_shots(state))
            if plan.scene_indexes:
                included.intersection_update(plan.scene_indexes)
            for key in DELIVERY_SCENE_STEPS:
                if key in plan.nodes:
                    authorized[key] = sorted(included | set(authorized.get(key, [])))
        task = dict(id=run["goal_id"], objective=plan.message or plan.instruction or plan.settings.user_request,
                    authorized=authorized,
                    start_revision=plan.revision, allowed_nodes=plan.nodes, scene_indexes=plan.scene_indexes,
                    limits=run["ceilings"], attempts=[], delegations=[], findings=[], replans=0,
                    boundaries=dict(real_images=plan.real_images, real_video=plan.real_video,
                                    local_speech=plan.local_speech, use_llm=plan.use_llm))
        if plan.goal.deliverable in {"manifest", "mp4"}:
            task["delivery_shots"] = film_shots(state)
    else:
        if any(set(ids) - set(task["authorized"].get(k, []))
               for k, ids in {**estimate["scopes"], **estimate.get("after_pause", {})}.items()):
            raise Conflict("本次执行超出原导演任务的授权镜头，请重新规划")
        # The current batch can be much smaller than the original objective.
        # A resumed task must retain its acceptance criteria and audit trail.
        estimate["goal"]["criteria"] = task["criteria"]
    # Archive-only continuations have a mock plan mode. Record a revised mix
    # only when the user has confirmed a plan that still includes local export.
    if plan.goal.deliverable == "mp4" and "video_integration" in plan.nodes:
        task["export_mode"] = plan.export_mode
    task.update(**deepcopy(estimate["goal"]), status="running", detail="按已确认范围调度", checks=[],
                limits=run["ceilings"])
    attempt = dict(run_id=run["id"], revision=plan.revision, scopes=deepcopy(estimate["scopes"]))
    # A later continuation replaces the live plan. Keep the boundaries the
    # user saw at this checkpoint, including work left for the next batch.
    if plan.pause_after:
        attempt["pause_after"] = plan.pause_after
    for key in ("held", "after_pause", "reused"):
        if estimate.get(key):
            attempt[key] = deepcopy(estimate[key])
    if task["deferred"]:
        attempt["deferred"] = deepcopy(task["deferred"])
    if task["blockers"]:
        attempt["blockers"] = task["blockers"].copy()
    task["attempts"].append(attempt)
    state["director_task"] = task
    task["checks"] = progress(state)


def delegate(state, assigned):
    task = state.get("director_task")
    if not task:
        return {}
    delegated = {}
    run_id = state["run"]["id"]
    attempts = task["attempts"]
    for key, ids in assigned.items():
        if key not in task["allowed_nodes"] or set(ids) - set(task["scopes"].get(key, [])):
            raise ValueError("专业任务超出导演授权的步骤或镜头")
        # A correction owns only its own affected shots. Subsequent steps and
        # independent branches still belong to the plan which requested them.
        number = next((len(attempts) - offset for offset, attempt in enumerate(reversed(attempts))
                       if attempt["run_id"] == run_id and set(ids) <= set(attempt["scopes"].get(key, []))), None)
        if number is None:
            raise ValueError("当前计划没有授权本次专业任务")
        entry = dict(id=uuid4().hex, parent=task["id"], run_id=run_id, role=BY_ID[key].agent,
                     node=key, tools=[key], resource=resource(key), scope=ids.copy(),
                     input_revision=state["revision"] + 1, round=number,
                     expected=BY_ID[key].label, status="running")
        task["delegations"].append(entry)
        delegated[key] = entry
    return delegated


_SUPPLIED_STEPS = {
    "generate_ref_images": ("asset_binding",),
    "video_generation": ("asset_binding", "generate_ref_images"),
}


def _remaining_inputs(state, key, ids):
    """Exclude only prerequisites replaced by a manual input on this checkpoint."""
    run = state.get("run") or {}
    supplied = run.get("supplied", {})
    needed = set(ids)
    for target, parents in _SUPPLIED_STEPS.items():
        if key in parents:
            needed.difference_update(set(supplied.get(target, ())) & set(state["valid"].get(target, ())))
    if key == "asset_binding" and supplied and run["plan"].get("scene_indexes"):
        # The very first 06 is provisionally expanded to all shots. With
        # existing media the planner only needs the user's actual selection.
        needed.intersection_update(run["plan"]["scene_indexes"])
    return sorted(needed)


def _record_supplied_input(state, task, run, override, scene):
    """Keep original grants for audit. A user-supplied clip needs neither 06 nor 07."""
    for step, ids in list(run.get("supplied", {}).items()):
        current = sorted(set(ids).intersection(state["valid"].get(step, [])))
        if current:
            run["supplied"][step] = current
        else:
            del run["supplied"][step]
    if override not in _SUPPLIED_STEPS or scene not in state["valid"].get(override, []):
        return
    grants = task["authorized"] if task else run.get("local_scope", run["remaining"])
    parents = _SUPPLIED_STEPS[override]
    if scene not in grants.get(override, []) or not any(scene in grants.get(k, []) for k in parents):
        return
    supplied = run.setdefault("supplied", {})
    supplied[override] = sorted({*supplied.get(override, []), scene})
    # This also applies to a confirmed paid plan. Only *remove* work here.
    for key in parents:
        if key in run["pending"]:
            run["remaining"][key] = _remaining_inputs(state, key, run["remaining"][key])
            if not run["remaining"][key]:
                run["pending"].remove(key)


def _approved_scope(state, task, key):
    """An explicit cut may narrow delivery while the original authorization remains auditable."""
    ids = task["authorized"].get(key, [])
    if key in DELIVERY_SCENE_STEPS and task.get("delivery_shots"):
        return sorted(set(ids).intersection(film_shots(state)))
    return _remaining_inputs(state, key, ids)


def progress(state):
    """Count effective outputs only. Old results still awaiting replacement are not progress."""
    task, run = state.get("director_task"), state.get("run") or {}
    if not task or task.get("id") != run.get("goal_id"):
        return []
    checks = []
    for key in DEPS:
        ids = _approved_scope(state, task, key)
        if not ids:
            continue
        ready = set(state["valid"].get(key, [])) - set(run["remaining"].get(key, []))
        ready.difference_update(run.get("held", {}).get(key, []))
        if key == "quality_check" and task["deliverable"] == "mp4":
            ready -= {r["scene_index"] for r in state["outputs"].get(key, []) if r.get("file_status") == "failed"}
        missing = sorted(set(ids) - ready)
        checks.append(dict(node=key, label=BY_ID[key].label, scope=ids, passed=not missing, missing=missing))
    if task["deliverable"] == "mp4" and task["require_review"]:
        cuts = (state.get("edit_decision") or {}).get("cuts", [])
        approved = {r["scene_index"] for r in state["outputs"].get("video_generation", [])
                    if r["scene_index"] in state["valid"].get("video_generation", [])
                    and review_covers(r, cuts)}
        ids = film_shots(state)
        missing = sorted(set(ids) - approved)
        checks.append(dict(label="逐镜人工审片", scope=ids, passed=not missing, missing=missing))
    if task.get("require_frame_review"):
        ids = run.get("remaining", {}).get("video_generation", [])
        if not ids and run["status"] == "running":
            ids = task["deferred"].get("video_generation", [])
        missing = pending_frames(state, ids, replacing=run.get("remaining", {}).get("generate_ref_images", []))
        checks.append(dict(kind="frame_review", label="参考帧人工审阅", scope=ids, passed=not missing, missing=missing))
    if task.get("require_voice_review"):
        ids, pending = narration_review(state)
        missing = sorted(set(pending) | (set(ids) & set(run["remaining"].get("voiceover", []))))
        checks.append(dict(label="旁白试听定版", scope=ids, passed=bool(ids) and not missing, missing=missing))
    return checks


def review_issues(state, key, ids, *, offline=False):
    """Cross-check new output against the actual upstream versions used by the task."""
    out = state["outputs"]
    shots = {r["scene_index"]: r for r in out.get("storyboard", [])}
    result = out[key]
    if key == "video_integration":
        manifest = offline or state["run"]["plan"].get("export_mode", "mock") == "mock"
        issue = delivery_issue(state, manifest=manifest, plan=None if manifest else state["run"]["plan"])
        return [(0, issue)] if issue else []
    if key not in AUTO_REPAIR and key != "voiceover":
        return []
    errors = []
    if key == "voiceover":
        for row in result:
            i = row["scene_index"]
            if i not in ids:
                continue
            shot = shots[i]
            expected = shot.get("dialogue_or_voiceover", "") if state["settings"]["voiceover"] else ""
            if (row.get("text") != expected or row.get("duration") != shot["duration"]
                    or row.get("audio_mode") != state["settings"]["audio_mode"]):
                errors.append((i, "声音安排与分镜台词、时长或声音模式不一致"))
            elif (not offline and state["run"]["plan"].get("local_speech") and expected.strip()
                  and not row.get("audio_url", "").startswith("studio-speech://")):
                errors.append((i, "缺少本镜要求的本地试听"))
    elif key == "subtitles":
        start = 0
        voices = {v["scene_index"]: v for v in out["voiceover"]}
        captions = {s["scene_index"]: s for s in result}
        for i, shot in shots.items():
            end = start + shot["duration"]
            if i in ids:
                row = captions[i]
                if (row.get("start"), row.get("end"), row.get("text")) != (start, end, shot.get("caption") or voices[i]["text"]):
                    errors.append((i, "字幕与分镜或旁白不一致"))
            start = end
    elif key == "asset_binding":
        planned = assignments(state, state.get("assets", []))
        for row in result:
            i = row["scene_index"]
            if i in ids and planned.get(i) != (row.get("assets"), []):
                errors.append((i, "绑定素材、版本或参考视角与当前分镜选材不一致"))
    elif key == "quality_check":
        clips = {v["scene_index"]: v for v in out["video_generation"]}
        cuts = (state.get("edit_decision") or {}).get("cuts", [])
        for row in result:
            i = row["scene_index"]
            if i in ids and (issue := inspection_issue(clips[i], row, cuts, offline=offline)):
                errors.append((i, issue))
    elif key == "timeline":
        if issue := timeline_issue(state, (state.get("run") or {}).get("manifest_gaps", [])):
            errors.append((0, issue))
    elif key == "asset_management" and (issue := archive_issue(state)):
        errors.append((0, issue))
    return errors


def review_output(state, key, ids, clear, invalidate, *, can_replan=True):
    """Review before checkpointing a result, including successful siblings of a failed tool."""
    task = state.get("director_task")
    if not task:
        return ""
    run = state["run"]
    revision = state["revision"] + 1
    issues = review_issues(state, key, ids)
    if not issues:
        reports = state["outputs"].get("quality_check", []) if key == "quality_check" else []
        failed = {r["scene_index"] for r in reports if r.get("file_status") == "failed"}
        for finding in task["findings"]:
            if (finding["node"] == key and not finding.get("resolved")
                    and set(finding.get("scope", [])) <= set(ids) - failed):
                finding["resolved"] = revision
        if key == "quality_check":
            hold_failed_media(state, run)
        return ""
    affected = sorted({i for i, _ in issues})
    detail = "、".join(dict.fromkeys(s for _, s in issues))
    inputs = [state["outputs"].get(d) for d in DEPS[key]]
    if key == "asset_binding":
        inputs += [state.get("assets"), state["outputs"].get("key_elements"), state["outputs"].get("brief")]
    if key == "quality_check":
        inputs.append(state.get("edit_decision"))
    if key == "timeline":
        inputs += [state.get("edit_decision"), state.get("voice_approvals"),
                   state["outputs"]["voiceover"], state["outputs"].get("video_generation"), run.get("manifest_gaps")]
    if key == "video_integration":
        inputs += [state.get("edit_decision"), run["plan"]["export_mode"]]
    if key == "asset_management":
        inputs += [state["outputs"].get("storyboard"), state["outputs"].get("asset_binding")]
    evidence = fingerprint([key, issues, inputs])
    repeated = any(r.get("evidence") == evidence for r in task["findings"])
    # Only the manifest form of step 13 is deterministic. An MP4 render
    # always requires a new preview, even if the tool returned a placeholder.
    local = (key in AUTO_REPAIR or key == "voiceover" and not run["plan"].get("local_speech")
             or key == "video_integration" and run["plan"]["export_mode"] == "mock")
    retry = (can_replan and not repeated and task["replans"] < task["max_replans"]
             and local and set(affected) <= set(task["scopes"][key]))
    task["findings"].append(dict(node=key, scope=affected, revision=revision, detail=detail,
                                  evidence=evidence, action="repair" if retry else "pause"))
    clear(state, key, affected)
    invalidate(state, key, affected)
    run["remaining"][key] = sorted(set(run["remaining"].get(key, [])) | set(affected))
    run["pending"][:] = [k for k in DEPS if run["remaining"].get(k)]
    if not retry:
        return detail + "，自动修正已停止，请人工复核"
    task["replans"] += 1
    task.update(detail=detail + "，只重做受影响的" + BY_ID[key].label)
    task["attempts"].append(dict(run_id=run["id"], revision=revision,
                                 scopes={key: affected}, reason=detail))
    return ""


def include_deferred(state):
    """Keep blocked delivery steps on a breakpoint, error or worker interruption."""
    run, task = state["run"], state["director_task"]
    for key, ids in task["deferred"].items():
        run["remaining"][key] = sorted(set(run["remaining"].get(key, [])) | set(ids))
    run["pending"] = [k for k in DEPS if run["remaining"].get(k)]


def wait_for_inputs(state):
    run, task = state["run"], state["director_task"]
    include_deferred(state)
    initial = "等待分镜完成后逐镜确认旁白试听"
    if initial in task["blockers"] and not run["remaining"].get("storyboard"):
        ids, pending = narration_review(state)
        task["blockers"].remove(initial)
        if pending:
            task["blockers"].append("等待第 " + "、".join(map(str, pending)) + " 镜旁白试听定版")
        elif not ids:
            task["blockers"].append("当前剪辑没有旁白，请先补充台词或改用无旁白交付")
    run.update(status="paused", active=[], detail="。".join(task["blockers"]))
    task.update(status="waiting_input", detail=run["detail"], checks=progress(state))


def _local_preparation(task, run):
    """A mock trial cannot stand in for a requested paid deliverable."""
    boundaries = task["boundaries"] if task else run["plan"]
    return not any(boundaries.get(k) for k in ("use_llm", "real_images", "real_video"))


def retry_targets(state):
    """Offer the failed assignment only. Other pending shots were never attempted."""
    run, task = state.get("run"), state.get("director_task")
    if (not run or run["status"] not in {"failed", "paused"} or not run["pending"]
            or task and (task["id"] != run.get("goal_id") or task["status"] == "reconcile")):
        return []
    plan = run["plan"]
    result = []
    seen = set()
    for row in reversed(state["logs"]):
        key = row["node"]
        nested_voice = key == "voiceover" and row.get("parent_run_id") == run["id"] and row.get("speech_timing")
        if (not nested_voice and row.get("run_id") != run["id"] or row["status"] != "failed" or not row.get("revision")
                or key not in run["pending"] or key == "asset_management"
                or key in PREPARATION and (not _local_preparation(task, run) or plan.get("source_assets"))
                or key == "video_generation" and task and task.get("require_frame_review")):
            continue
        if key == "video_integration":
            # Never retry the export through this shortcut. A narration error
            # can instead be corrected with one authorized, local audition.
            timing = row.get("speech_timing")
            if not timing or not task or task.get("export_mode") != "narration":
                continue
            index = timing["scene_index"]
            if (("voiceover", index) not in seen and index not in state.get("locks", {}).get("voiceover", [])
                    and all(index in _approved_scope(state, task, step) for step in ("voiceover", "subtitles"))
                    and "timeline" in task["authorized"] and speech_repair.current(state, timing)):
                result.append(dict(node="voiceover", scope=[index], revision=row["revision"]))
            continue
        pending = set(run["remaining"].get(key, []))
        if key == "voiceover" and pending.intersection(state.get("locks", {}).get(key, [])):
            pending.difference_update(state["locks"][key])
        if ids := sorted(i for i in row["scope"] if i in pending and (key, i) not in seen):
            seen.update((key, i) for i in ids)
            result.append(dict(node=key, scope=ids, revision=row["revision"]))
    return result


def retry_plan(state, source=None, line=None):
    targets = retry_targets(state)
    if source is not None:
        targets = [entry for entry in targets if entry["revision"] == source]
    if not targets:
        raise ValueError("没有可单独重试的本地失败步骤。涉及模型、媒体提交或导出时，请核对原任务并预览剩余步骤")
    if len(targets) > 1:
        raise ValueError("多个步骤未完成，请在任务进度中选择要单独重试的步骤")
    target, = targets
    previous = state["run"]["plan"]
    key, ids = target["node"], target["scope"]
    entry = next(row for row in state["logs"] if row.get("revision") == target["revision"])
    speech = key == "voiceover" and bool(previous.get("local_speech") or entry.get("speech_timing"))
    voice = speech_repair.advice(state, ids[0], entry.get("speech_timing")) if speech and len(ids) == 1 else None
    changes = []
    if line is not None:
        if not voice or not line.strip():
            raise ValueError("只有单镜试听可调整台词，请填写非空文案")
        if voice["text"] != line.strip():
            changes.append(ShotChange(scene_index=ids[0], field="dialogue_or_voiceover", value=line.strip()))
    return target, voice, Plan(
        revision=state["revision"], settings=state["settings"], nodes=[key],
        scene_indexes=[] if ids == [0] else ids, local_speech=speech, changes=changes,
        instruction=previous.get("instruction", ""), goal=DirectorGoal(deliverable="audition" if speech else "steps"),
        reply=f"只重试 v{target['revision']} 未完成的{BY_ID[key].label}，使用当前输入和原调试指令。"
              "其他步骤和未尝试的镜头留到继续时执行。本轮不调用外部模型。",
    )


def interrupted_by_debug(state, plan, estimate):
    """Only insert local work that can return to the original checkpoint."""
    task, run = state.get("director_task"), state.get("run")
    if (not run or not run["pending"] or run["status"] not in {"paused", "failed"} or plan.resume_id or plan.pause_after
            or task and run.get("goal_id") != task["id"]
            or plan.export_mode != "mock" or (plan.goal and plan.goal.deliverable not in {"steps", "audition", "manifest"})
            or not (plan.nodes or plan.changes) or plan.real_images or plan.real_video
            or plan.source_assets or "asset_management" in plan.nodes
            or (estimate["goal"] and estimate["goal"]["blockers"])
            or any(change.field not in {"dialogue_or_voiceover", "caption", "sfx"} for change in plan.changes)
            or plan.settings.model_dump() != state["settings"]):
        return None
    if early := set(plan.nodes) & PREPARATION:
        if (not _local_preparation(task, run) or plan.use_llm
                or plan.goal and plan.goal.deliverable != "steps"
                or "video_generation" in early and task and task.get("require_frame_review")):
            return None
        # Check the resolved scope: a first storyboard or binding may need all
        # shots even when the user selected a single shot on the canvas.
        allowed = task["authorized"] if task else run.get("local_scope", run["remaining"])
        if any(k not in allowed or set(estimate["scopes"].get(k, [])) - set(allowed[k]) for k in early):
            return None
    return dict(task=task, run=run, label=task["label"] if task else "画布调试")


def return_from_debug(state, root):
    debug = state.get("run") or {}
    previous = debug.pop("return_to", None)
    if not previous:
        return
    # This user-initiated run has its own scope and checks. Do not expand the
    # parent authorization or count it as an automatic repair attempt.
    child = state.get("director_task") or {}
    logs = [row for row in state["logs"] if row["run_id"] == debug["id"] and row.get("revision")]
    result = dict(run_id=debug["id"], status=debug["status"], nodes=debug["plan"]["nodes"],
                  scene_indexes=debug["plan"]["scene_indexes"], revision=state["revision"] + 1,
                  traces=[dict(node=r["node"], revision=r["revision"]) for r in logs],
                  detail=child.get("detail") or debug["detail"])
    task, run = previous["task"], previous["run"]
    state["run"] = run
    if task:
        state["director_task"] = task
        task["local_runs"] = [*task.get("local_runs", [])[-23:], result]
    else:
        state.pop("director_task", None)
    checked = {i for row in logs if row["status"] == "success" and row["node"] == "quality_check"
               for i in row["scope"]}
    failed = checked & _failed_files(state) if task and task["deliverable"] == "mp4" else set()
    if failed:
        result.update(status="failed", detail=_file_blocker(failed))
    if task and checked:
        passed = {r["scene_index"] for r in state["outputs"].get("quality_check", [])
                  if r["scene_index"] in state["valid"].get("quality_check", []) and r.get("file_status") == "passed"}
        for finding in task["findings"]:
            if (finding["node"] == "quality_check" and not finding.get("resolved")
                    and checked.intersection(finding["scope"]) and set(finding["scope"]) <= passed):
                finding["resolved"] = result["revision"]
    for row in logs:
        key = row["node"]
        if row["status"] == "success" and key in run["remaining"]:
            if key == "video_integration" and run["plan"].get("export_mode", "mock") != "mock":
                continue
            satisfied = set(row["scope"]) & set(state["valid"].get(key, []))
            if key == "voiceover" and run["plan"].get("local_speech"):
                satisfied.difference_update(v["scene_index"] for v in state["outputs"]["voiceover"]
                                             if v["text"].strip() and not v["audio_url"].startswith("studio-speech://"))
            run["remaining"][key] = sorted(set(run["remaining"][key]) - satisfied)
    run.update(status="paused", active=[])
    after_manual_change(state)
    if task:
        for finding in task["findings"]:
            key, scope = finding["node"], set(finding.get("scope", []))
            if (finding.get("resolved") or finding["action"] != "pause" or not scope
                    or scope.intersection(run["remaining"].get(key, []))
                    or not scope <= set(state["valid"].get(key, []))):
                continue
            if any(r["node"] == key and r["status"] == "success" and scope.intersection(r["scope"]) for r in logs):
                finding["resolved"] = result["revision"]
    if not run["pending"]:
        run.update(status="success", active=[], detail="局部调试已完成剩余步骤")
        finish(state, root)
        return
    detail = "局部调试结束，请预览剩余步骤"
    if debug["status"] != "success":
        detail = f"局部调试未完成 · {debug['detail']}。原任务已保留"
    elif failed:
        detail = result["detail"] + "。原任务已保留"
    elif child.get("deliverable") == "audition":
        detail = "试听已就绪，可在镜头素材中定版。原任务已保留"
    elif child.get("deliverable") == "manifest":
        retained = "原 MP4 任务" if task and task["deliverable"] == "mp4" else "原任务"
        detail = f"已生成剪辑清单。{retained}已保留，继续前请预览剩余步骤"
    state["run"].update(edited=True, detail=detail)
    if task and task["status"] != "reconcile":
        task.update(detail=detail)


def after_manual_change(state, override="", scene=None):
    """Re-evaluate only approved local dependencies when a user supplies new material."""
    task = state.get("director_task")
    run = state.get("run")
    if task and task["status"] == "rejected" and task.get("rework") and run and run["status"] == "paused":
        if state["valid"].get("video_integration") and not state["outputs"]["video_integration"].get("simulated"):
            return
        task.pop("acceptance", None)
        task.update(status="paused")
    if task and task["status"] in {"completed", "rejected"}:
        replaced = override in task["authorized"] and (scene is None or scene in task["authorized"][override])
        if replaced or any(set(_approved_scope(state, task, k)) - set(state["valid"].get(k, []))
                           for k in task["authorized"]):
            task.update(status="stale", detail="交付依赖已变化，可按新版本重新预览", checks=[])
        return
    if not run or (task and task.get("id") != run.get("goal_id")) or run["status"] not in {"failed", "paused"}:
        return
    _record_supplied_input(state, task, run, override, scene)
    mp4 = task["deliverable"] == "mp4" if task else run["plan"].get("export_mode", "mock") != "mock"
    pending = set(run["pending"])
    offline = _local_preparation(task, run)
    for key in DEPS:
        # Reopen only the original offline scope. In particular, changing a
        # storyboard can invalidate just one binding and frame in an earlier
        # batch. A local edit must never add a new chargeable submission.
        if key in PREPARATION and not offline:
            continue
        if task:
            authorized = set(_approved_scope(state, task, key))
        else:
            original = run.get("local_scope", run["remaining"])
            if key not in original:
                continue
            authorized = set(_remaining_inputs(state, key, original[key]))
            if key in DELIVERY_SCENE_STEPS and "timeline" in run["plan"]["nodes"]:
                authorized.intersection_update(film_shots(state))
        missing = authorized - set(state["valid"].get(key, []))
        if key == "quality_check" and mp4:
            missing.update(authorized & _failed_files(state))
        if key == "voiceover" and (run["plan"].get("local_speech") or task and task.get("require_voice_review")):
            # A text-only correction by another tool may have completed 10
            # without producing the audition the parent task still requires.
            missing.update(r["scene_index"] for r in state["outputs"].get(key, [])
                           if r["scene_index"] in authorized and r["text"].strip()
                           and not r["audio_url"].startswith("studio-speech://"))
        if key == "video_integration" and mp4 and state["outputs"].get(key, {}).get("simulated"):
            missing = authorized
        if key == "timeline" and mp4 and any(t.get("source") == "missing" for t in state["outputs"].get(key, [])):
            missing = authorized
        remaining = missing | (set(run["remaining"].get(key, [])) & authorized)
        if remaining:
            pending.add(key)
            run["remaining"][key] = sorted(remaining)
        elif key in pending:
            pending.remove(key)
            run["remaining"][key] = []
    run["pending"] = [k for k in DEPS if k in pending]
    if not task:
        return
    task["checks"] = progress(state)
    if task["status"] != "reconcile":
        task.update(status="paused", detail="输入已更新，继续时重新核对剩余步骤")


def _check_pending_voices(state, root):
    """A pending MP4 may repair its own auditions, never user recordings or locked takes."""
    task, run = state.get("director_task"), state.get("run")
    if (not task or not run or task["id"] != run.get("goal_id") or task["deliverable"] != "mp4"
            or not task.get("require_voice_review") or not task.get("boundaries", {}).get("local_speech")
            or run["status"] not in {"failed", "paused"} or "video_integration" not in run["pending"]
            or task["status"] not in {"paused", "failed", "waiting_input"}):
        return
    missing = set(missing_speech(root, state)).intersection(film_shots(state))
    if not missing:
        return
    protected = set(state.get("locks", {}).get("voiceover", []))
    protected.update(v["scene_index"] for v in state["outputs"].get("voiceover", [])
                     if v.get("source") in SELECTED_VOICES)
    repair = missing - protected
    # A new WAV changes the subtitle and timeline inputs. No implicit grant
    # to rerun those dependencies, even when the approval gate is mandatory.
    repair.intersection_update(_approved_scope(state, task, "voiceover"), _approved_scope(state, task, "subtitles"))
    if repair and "timeline" in task["authorized"]:
        for key, ids in (("voiceover", repair), ("subtitles", repair), ("timeline", {0})):
            run["remaining"][key] = sorted(set(run["remaining"].get(key, [])) | ids)
        run["pending"] = [k for k in DEPS if run["remaining"].get(k)]
    run["edited"] = True
    if run["status"] != "failed":
        detail = "第 " + "、".join(map(str, sorted(missing))) + " 镜试听缺失或内容变化。"
        if repair and "timeline" in task["authorized"]:
            detail += "可预览补做第 " + "、".join(map(str, sorted(repair))) + " 镜试听，完成后需重新定版。"
        if missing - repair:
            detail += "请恢复已选录音或处理锁定的旁白。"
        task.update(status="waiting_input", detail=detail)
        run["detail"] = detail
    task["checks"] = progress(state)
    for check in task["checks"]:
        if check["label"] == "旁白试听定版":
            check.update(passed=False, missing=sorted(missing.union(check["missing"])))


def check_delivery_file(state, root):
    """Reopen only affected local work, including partial progress between attempts."""
    task, run = state.get("director_task"), state.get("run")
    if (task and task["deliverable"] == "audition"
            and task["status"] in {"completed", "paused", "failed", "waiting_input"}
            and run and run["status"] in {"success", "paused", "failed"} and run.get("goal_id") == task["id"]):
        missing = sorted(set(missing_speech(root, state)) & set(task["authorized"].get("voiceover", [])))
        if missing:
            detail = "第 " + "、".join(map(str, missing)) + " 镜试听缺失或内容变化，请重新配音或导入录音"
            run["remaining"]["voiceover"] = sorted(set(run["remaining"].get("voiceover", [])) | set(missing))
            run.update(pending=[k for k in DEPS if run["remaining"].get(k)], edited=True)
            # Keep the original failure and its retry scope distinct from a
            # file lost later. The whole checkpoint can still be resumed.
            if run["status"] != "failed":
                run.update(status="paused", active=[], detail=detail)
                task.update(status="waiting_input", detail=detail)
            task["checks"] = progress(state)
        return
    delivery = state["outputs"].get("video_integration", {})
    key = delivery.get("video_key")
    if (not key or delivery.get("simulated") or not state["valid"].get("video_integration")
            or recorded_media_available(root, state, key)):
        return _check_pending_voices(state, root)
    state["valid"].update(video_integration=[], asset_management=[])
    if not task or task["deliverable"] != "mp4":
        return
    detail = "成片文件已缺失或内容发生变化，请重新预览本地导出"
    task.pop("acceptance", None)
    if (not run or task["id"] != run.get("goal_id") or task.get("export_mode", run["plan"].get("export_mode", "mock")) == "mock"
            or run["status"] not in {"success", "paused"}):
        task.update(status="stale", detail=detail, checks=[])
        return
    for step in ("video_integration", "asset_management"):
        if step in task["allowed_nodes"]:
            run["remaining"][step] = [0]
    run.update(status="paused", pending=[k for k in DEPS if run["remaining"].get(k)], active=[],
               edited=True, detail=detail)
    task.update(status="waiting_input", detail=detail, checks=progress(state))
    _check_pending_voices(state, root)


def finish(state, root, pending_cost=False):
    rejoin(state["run"])
    task = state.get("director_task")
    if not task:
        return
    run, out = state["run"], state["outputs"]
    task["detail"] = run["detail"]
    if run["status"] != "success":
        task["status"] = "reconcile" if pending_cost else run["status"]
        if task["blockers"] and not run["pending"] and run["status"] == "paused":
            wait_for_inputs(state)
        elif task["deferred"]:
            include_deferred(state)
        task["checks"] = progress(state)
        if run["status"] == "failed":
            for key in run["active"] or [""]:
                entry = next((row for row in reversed(task["delegations"]) if row["node"] == key
                              and row["run_id"] == run["id"] and row["status"] == "failed"), {})
                task["findings"].append(dict(node=key, revision=state["revision"], scope=entry.get("scope", []),
                                             detail=entry.get("detail", run["detail"]),
                                             action="reconcile" if pending_cost and resource(key) in {"image", "video"}
                                             else "pause"))
        return
    if task["blockers"]:
        wait_for_inputs(state)
        return
    checks = progress(state)
    delivery = out.get("video_integration", {})
    if task["deliverable"] == "mp4":
        key = delivery.get("video_key")
        exists = bool(key and not delivery.get("simulated") and
                      recorded_media_available(root, state, key))
        checks.append(dict(label="可下载的 MP4", passed=exists))
    elif task["deliverable"] == "manifest":
        checks.append(dict(label="剪辑清单", passed=bool(delivery.get("simulated") and delivery.get("tracks"))))
        if task.get("manifest_gaps"):
            checks.append(dict(label="缺片位置已标注", passed=delivery.get("missing_shots") == task["manifest_gaps"]))
    elif task["deliverable"] == "audition":
        voices = [r for r in out.get("voiceover", []) if r["text"].strip() and
                  (not task["scene_indexes"] or r["scene_index"] in task["scene_indexes"])]
        missing = missing_speech(root, state)
        checks.append(dict(label="本地试听 WAV", passed=bool(voices) and all(
            row["audio_url"].startswith("studio-speech://") and row["scene_index"] not in missing for row in voices)))
    task.update(checks=checks, result_revision=state["revision"] + 1)
    failures = [row["label"] for row in checks if not row["passed"]]
    if failures:
        detail = "未通过交付检查 · " + "、".join(failures)
        task.update(status="waiting_input", detail=detail)
        run.update(status="paused", detail=detail)
    else:
        detail = {"manifest": "已生成剪辑清单，未导出 MP4", "mp4": "MP4 文件检查通过，等待成片验收",
                  "audition": "试听已就绪，可在镜头素材中确认定版"}.get(task["deliverable"], "已完成所选步骤")
        if task.get("manifest_gaps"):
            detail += "。第 " + "、".join(map(str, task["manifest_gaps"])) + " 镜待补原片"
        if task.pop("rework", None):
            task.pop("acceptance", None)
        task.update(status="completed", detail=detail)
