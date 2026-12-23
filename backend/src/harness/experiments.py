"""Read-only plan trials and isolated replay of a specialist's historical inputs."""
from __future__ import annotations

import hashlib
import json
import re
import time
from copy import deepcopy
from functools import cache
from uuid import uuid4

from agents.specialist import invoke, tool_context
from agents.shot_scope import STEP_GROUP, normalize, scene_indexes
from agents.step_scope import numbered_steps
from graphs.studio import BY_ID, DEPS, Plan, ancestors
from harness.continuation import resume_plan
from services.media_policy import media_session
from services.project_media import media_path
from services.studio_assets import reference_path
from services.studio_models import rack
from services.studio_runtime import Conflict, fingerprint
from settings import BACKEND_ROOT

_TEMPLATES = {
    "brief": ["studio_creative", "studio_mock"], "outline_gen": ["outline_gen", "studio_mock"],
    "story_gen": ["story_gen", "studio_creative", "studio_mock"], "storyboard": ["storyboard", "studio_creative", "studio_mock"],
    "key_elements": ["key_elements", "studio_mock"], "generate_ref_images": ["reference_image"],
    "video_generation": ["reference_image"],
}
# Trial artifacts must never replace a paid shot or a confirmed mix.
_PREVIEW_ONLY = {"video_generation", "generate_ref_images", "voiceover", "video_integration", "asset_management"}


def offline_plan(original):
    """A production plan may define scope, but none of its dispatch permissions transfer."""
    return original.model_copy(deep=True, update=dict(
        use_llm=False, real_images=False, real_video=False, local_speech=False, export_mode="mock", goal=None,
    ))


def trial_command(message, selected_nodes, selected_shots):
    """Recognize explicit local debugging before model planning or chat automation."""
    text = normalize(message).rstrip("。！!")
    turn = re.fullmatch(r"(?:请帮我|帮我|请)?(?:离线|隔离|模拟)(?:试跑|复测)第?(\d{1,6})轮(?:计划|执行记录)?", text)
    if turn:
        return dict(round=int(turn[1]))
    match = re.fullmatch(r"(?:请帮我|帮我|请)?(?:先|只|仅|想|只想)?(?:(补齐上游)[，,]?)?"
                         r"(?:离线|隔离|模拟)试跑(?:一下)?(.*)", text)
    if not match:
        if re.search(r"(?:离线|隔离|模拟)(?:试跑|复测)", text):
            raise ValueError("离线试跑请单独发送，例如“离线试跑全流程”。本次未执行或保存步骤")
        return None
    fill, scope = match.groups()
    if not fill and scope in {"剩余步骤", "剩余任务", "未完成的步骤", "原任务剩余步骤"}:
        return dict(resume=True)
    options = dict(fill_inputs=bool(fill))
    shot = re.match(r"第\d{1,3}(?:(?:、|,|，|和|及|到|至|[-~])第?\d{1,3})*(?:个)?(?:镜头?|分镜)的?", scope)
    ids = scene_indexes(shot[0]) if shot else selected_shots
    if shot:
        scope = scope[shot.end():]
    if re.fullmatch(r"(?:画布)?(?:选中|所选)的?(?:步骤|节点)", scope):
        if not selected_nodes:
            raise ValueError("请先选择试跑步骤，或指定画布编号")
        return dict(nodes=selected_nodes, scene_indexes=ids, **options)
    if scope in {"全流程", "完整流程", "全部步骤"}:
        return dict(nodes=list(DEPS), scene_indexes=ids, **options)
    if STEP_GROUP.fullmatch(scope.removeprefix("到")):
        result = numbered_steps("调试" + scope, set())
        if result and result["nodes"]:
            return dict(**result, scene_indexes=ids, **options)
        if result:
            raise ValueError(result["reply"])
    raise ValueError("请指定离线范围，如“离线试跑第 2 镜的第 10、11 步”或“离线试跑全流程”")


def _snapshot(value):
    """Bound the diagnostic response, never the values passed between tools."""
    raw = json.dumps(value, ensure_ascii=False)
    return value if len(raw) <= 48_000 else raw[:48_000] + "\n… 仅显示前 48000 字符"


def chat_trial(studio, state, request):
    if "round" in request:
        return round_trial(studio, state, request["round"])
    if request.get("resume"):
        return trial_plan(studio, state, resume_plan(state))
    options = {k:v for k, v in request.items() if k != "fill_inputs"}
    plan = Plan(revision=state["revision"], settings=state["settings"], **options)
    return trial_plan(studio, state, plan, fill_inputs=request["fill_inputs"])


def with_upstream(state, original, estimate, root):
    """Resolve only missing ancestors of this segment, reusing the production dependency walk."""
    from harness.studio import clear_result, invalidate, preview

    targets = estimate["scopes"]
    blocked = set(original.goal.forbidden) if original.goal else set()
    # A simulated trial may stand in for the *selected* media tool. It cannot
    # invent footage or new approvals for a delivery waiting on actual files.
    if original.export_mode != "mock" or original.goal and (original.goal.require_frame_review or original.goal.allow_gaps):
        blocked.update({"generate_ref_images", "video_generation"} - targets.keys())
    allowed = set().union(*(ancestors(key, blocked=blocked) for key in targets))
    plan = offline_plan(original).model_copy(update={
        "nodes": [k for k in DEPS if k in allowed], "pause_after": "",
        "reuse_valid": True, "keep_existing_video": True,
    })
    # Reuse applies to prerequisites, never to a step explicitly due to rerun.
    scratch = deepcopy(state)
    for key, ids in targets.items():
        clear_result(scratch, key, ids)
        invalidate(scratch, key, ids)
    expanded = preview(scratch, plan, root=root, trial=True)
    if expanded["errors"]:
        raise ValueError("无法在当前范围补齐上游。" + "。".join(expanded["errors"]))
    scopes = expanded["scopes"]
    if any(ids != scopes.get(key) for key, ids in targets.items()):
        raise ValueError("补齐上游会改变已选步骤的镜头范围，请调整选区")
    added = {key: ids for key, ids in scopes.items() if key not in targets}
    if not added:
        raise ValueError("当前选区没有可补齐的上游步骤")
    return plan, expanded, added


def _try_step(draft, plan, key, ids, row):
    """Run without handing the specialist a project media location or a real provider."""
    from harness.goals import review_issues
    from harness.studio import merge_output, project_inputs

    inputs = project_inputs(draft, draft["run"], None)
    inputs.pop("_project")
    try:
        view = tool_context(key, inputs, ids)
        if "_assets" in view:
            from tools.production import Task
            view = Task(plan.model_copy(update={"nodes": [key]}), view, ids).inputs
        row["inputs"] = _snapshot(view)
        result, detail, duration = invoke(key, plan, inputs, ids)
        merge_output(draft, key, result, ids)
        row.update(output=_snapshot(result), duration_ms=duration)
        issues = review_issues(draft, key, ids, offline=True)
        if issues:
            raise ValueError("。".join(f"第 {i} 镜 · {why}" if i else why for i, why in issues))
        row.update(status="success", detail=detail)
        return result
    except (ValueError, RuntimeError, OSError) as exc:
        reason = str(exc)[:500] if isinstance(exc, ValueError) else "本地工具不可用，请检查输入与环境"
        row.update(status="failed", detail=reason)
        return None


def trial_plan(studio, state, original, *, fill_inputs=False):
    """Follow the current preview in memory, including stops, without claiming a job.

    Run one specialist at a time so the first defect in each branch is visible.
    Never fall back to yesterday's successful output when a replacement fails.
    """
    from harness.studio import apply_settings, validate_inputs

    estimate = studio.preview(state, original, trial=True)
    run_errors = estimate["errors"]
    goal = estimate["goal"] or {}
    added = {}
    plan = offline_plan(original)
    if fill_inputs:
        if not estimate["trial_can_fill"]:
            raise ValueError("当前计划没有可单独补齐的上游，请核对选区、断点和交付条件")
        plan, expanded, added = with_upstream(state, original, estimate, studio.store.path.parent)
        # Preserve the original checkpoint, deferred work and formal diagnostics.
        for key in ("scopes", "frame_plan", "video_plan", "missing_inputs"):
            estimate[key] = expanded[key]
        estimate["reused"] = {**estimate["reused"], **expanded["reused"]}
    elif estimate["errors"] and not estimate["trial_available"]:
        raise ValueError("。".join(estimate["errors"]))
    if not estimate["scopes"]:
        raise ValueError("当前没有可试跑的步骤，请检查复用、断点或待补充的输入")
    draft = deepcopy(state)
    apply_settings(draft, original)
    gaps = goal.get("manifest_gaps", [])
    draft["run"] = dict(plan=plan.model_dump(), manifest_gaps=gaps, frame_plan=estimate["frame_plan"],
                        video_plan=estimate["video_plan"])
    rows, stopped = [], set()
    with media_session(mock=True):
        for key, ids in estimate["scopes"].items():
            row = dict(node=key, agent=BY_ID[key].agent, scope=ids, inputs={}, status="blocked")
            rows.append(row)
            missing = [BY_ID[k].label for k in DEPS[key] if k in stopped]
            missing = missing or estimate["missing_inputs"].get(key) or validate_inputs(draft, key, ids, manifest_gaps=gaps)
            if missing:
                row["detail"] = "等待上游 · " + "、".join(missing)
                stopped.add(key)
                continue
            _try_step(draft, plan, key, ids, row)
            if row["status"] != "success":
                stopped.add(key)
    return dict(revision=state["revision"], passed=not stopped, steps=rows, instruction=plan.instruction,
                run_errors=run_errors, added=added,
                settings=plan.settings.model_dump(), reused=estimate["reused"], after_pause=estimate["after_pause"],
                held=estimate["held"], blockers=goal.get("blockers", []), deferred=goal.get("deferred", {}))


def round_trial(studio, current, number, task_id=None):
    """Retest every recorded assignment independently. No new run, job lease or trial row."""
    from agents.project_review import memory_conflicts
    from harness.studio import project_inputs, step_record

    task = current.get("director_task") or {}
    if task_id is not None and task_id != task.get("id"):
        raise Conflict("导演任务已变化，请重新选择轮次")
    if not task or not 1 <= number <= len(task["attempts"]):
        raise ValueError("找不到本轮计划，请先核对当前导演任务的执行轮次")
    attempt = task["attempts"][number - 1]
    rows = [d for d in task["delegations"] if d["round"] == number and d.get("revision")
            and d["status"] in {"success", "failed"}]
    if not rows:
        raise ValueError("这一轮没有已返回的专业任务，无法复测。可以预览剩余步骤")
    returned = {}
    for row in rows:
        returned.setdefault(row["node"], []).extend(row["scope"])
    if conflicts := memory_conflicts(current, returned):
        raise ValueError("。".join(conflicts))
    report = []
    omitted = {k: set(ids) for k, ids in attempt["scopes"].items()}
    deferred = attempt.get("deferred", {})
    # The same movie may occur in QC, timeline, export and archive inputs.
    # Check its digest once per request and never reuse it on a later trial.
    digest = cache(digest_file)
    with media_session(mock=True):
        for assignment in rows:
            entry, draft, _, previous = step_record(studio.store, current["id"], assignment["revision"])
            key, ids = entry["node"], entry["scope"]
            if (entry.get("delegation_id") != assignment["id"] or entry["run_id"] != attempt["run_id"]
                    or draft["run"]["id"] != attempt["run_id"] or draft["run"]["goal_id"] != task["id"]
                    or key != assignment["node"] or ids != assignment["scope"]
                    or entry["status"] != assignment["status"]
                    or entry["input_revision"] != assignment["input_revision"]
                    or not set(ids) <= omitted.get(key, set())):
                raise Conflict("执行记录与原始委派不一致，已停止复测")
            omitted[key].difference_update(ids)
            if not report and "deferred" not in attempt and not attempt.get("reason"):
                deferred = draft["director_task"].get("deferred", {})
            original = Plan.model_validate(draft["run"]["plan"])
            plan = offline_plan(original)
            inputs = project_inputs(draft, draft["run"], studio.store.path.parent)
            try:
                now = provenance(key, inputs, ids, digest=digest)
                notes, issues = dependency_changes(entry.get("provenance"), now)
                notes.extend(issues)
            except OSError:
                notes = ["无法读取历史依赖，请核对工程文件"]
            if ((key == "voiceover" and original.local_speech) or
                    (key == "video_integration" and original.export_mode != "mock") or
                    (key == "generate_ref_images" and original.real_images) or
                    (key == "video_generation" and original.real_video) or
                    (key in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard"} and original.use_llm)):
                notes.append("原步骤使用了模型或本机媒体工具，复测仅检查本地模拟结果")
            for finding in task["findings"]:
                if finding["node"] == key and finding["revision"] == entry["revision"]:
                    notes.append("当时复核 · " + finding["detail"])
            row = dict(node=key, agent=BY_ID[key].agent, scope=ids, inputs={})
            result = _try_step(draft, plan, key, ids, row)
            # A provider address, random take ID or new render is not comparable
            # to an offline placeholder. Only compare deterministic records.
            if entry["status"] == "failed":
                comparison = "failed"
            elif row["status"] != "success":
                comparison = "unavailable"
            elif key in _PREVIEW_ONLY or key in {"quality_check", "timeline"}:
                comparison = "records"
            else:
                comparison = "same" if result == previous else "changed"
            row["reference"] = dict(input_revision=entry["input_revision"], revision=entry["revision"],
                                    comparison=comparison, detail=entry["detail"], output=_snapshot(previous), notes=notes)
            report.append(row)
    return dict(revision=current["revision"], passed=all(r["status"] == "success" for r in report),
                historical=dict(round=number, start_revision=attempt["revision"], task_id=task["id"],
                                omitted={k:sorted(ids) for k,ids in omitted.items() if ids}),
                steps=report, settings=plan.settings.model_dump(), instruction=plan.instruction,
                run_errors=[], added={}, reused=attempt.get("reused", {}), after_pause=attempt.get("after_pause", {}),
                held=attempt.get("held", {}), deferred=deferred, blockers=attempt.get("blockers", []))


def digest_file(path):
    if not path.is_file() or path.is_symlink():
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def provenance(key, inputs, ids, *, digest=None):
    digest = digest or digest_file
    view = tool_context(key, inputs, ids)
    root, project = view.pop("_project", inputs["_project"])
    templates = {p: digest(BACKEND_ROOT / "prompts" / (p + ".md")) for p in _TEMPLATES.get(key, [])}
    files = {}
    for item in set(re.findall(r'(?:studio-(?:clip|reference|speech)://)?[a-f0-9]{32,64}\.(?:mp4|mkv|webm|mov|wav|png|webp|jpg)\b',
                               json.dumps(view, ensure_ascii=False))):
        name = item.split("://")[-1]
        if re.fullmatch(r"[0-9a-f]{64}\.(png|webp|jpg)", name):
            path = reference_path(root, project, name)
        elif re.fullmatch(r"[0-9a-f]{32}\.(mp4|mov|mkv|webm|wav)", name):
            path = media_path(root, project, name)
        else:
            continue
        files[name] = digest(path)
    return dict(inputs=fingerprint(view), templates=templates, files=files, models_revision=rack.revision)


def dependency_changes(prior, now):
    notes, blockers = [], []
    if not prior:
        notes.append("早期记录没有输入文件和模板摘要")
    else:
        if prior["templates"] != now["templates"]:
            notes.append("提示词已更新，本次使用当前模板")
        if prior["models_revision"] != now["models_revision"]:
            notes.append("模型配置版本已改变")
        if prior["files"] != now["files"] or prior["inputs"] != now["inputs"]:
            blockers.append("历史依赖或文件校验值已变化")
    if None in now["files"].values():
        blockers.append("历史文件缺失")
    return notes, blockers


def trial(studio, project, revision, current):
    from harness.goals import review_issues
    from harness.studio import step_record, validate_inputs, project_inputs

    entry, before, _, _ = step_record(studio.store, project, revision)
    key, ids = entry["node"], entry["scope"]
    original = Plan.model_validate(before["run"]["plan"])
    plan = offline_plan(original)
    root = studio.store.path.parent
    inputs = project_inputs(before, before["run"], root)
    now = provenance(key, inputs, ids)
    notes, blockers = dependency_changes(entry.get("provenance"), now)
    if original.real_images or original.real_video or original.use_llm or original.local_speech or original.export_mode != "mock":
        notes.append("历史模型、付费许可和音视频导出不会沿用")
    if key in _PREVIEW_ONLY:
        blockers.append("模拟媒体及其交付物仅供对比")
    # The trial's own draft is intentionally historical. Its upstream inputs must
    # still agree with the main project, including assets and project memory.
    dependencies = tool_context(key, inputs, ids)
    latest = tool_context(key, project_inputs(current, before["run"], root), ids)
    for ctx in [dependencies, latest]:
        ctx.pop(key, None)
    if (latest != dependencies or current["settings"] != before["settings"]
            or validate_inputs(current, key, ids)):
        blockers.append("当前项目依赖与历史版本不同，不能覆盖主线")
    if BY_ID[key].scope == "scene" and any(i not in current["valid"].get("storyboard", []) for i in ids):
        blockers.append("当前镜头已变化")
    with media_session(mock=True):
        result, detail, duration = invoke(key, plan, inputs, ids)
    if key not in _PREVIEW_ONLY:
        # A matching input fingerprint alone is insufficient: validate the
        # proposed output against its own original dependencies, too.
        draft = dict(before, outputs={**before["outputs"], key: result})
        for i, issue in review_issues(draft, key, ids):
            blockers.append(f"第 {i} 镜 · {issue}" if i else issue)
    data = dict(id=uuid4().hex, revision=current["revision"], source_revision=revision,
                input_revision=entry["input_revision"], node=key, scope=ids, output=result, detail=detail,
                duration_ms=duration, notes=notes, blockers=blockers, provenance=now)
    with studio.runtime.db(write=True) as db:
        db.execute("INSERT INTO studio_trials VALUES(?,?,?,?)",
                   (project, data["id"], time.time(), json.dumps(data, ensure_ascii=False)))
        db.execute("""DELETE FROM studio_trials WHERE project=? AND id NOT IN
                    (SELECT id FROM studio_trials WHERE project=? ORDER BY created DESC LIMIT 24)""", (project, project))
    return data


def adopt_trial(studio, state, identifier):
    from harness.goals import review_issues
    from harness.studio import after_edit, merge_output, project_inputs, validate_inputs

    with studio.runtime.db() as db:
        found = db.execute("SELECT result FROM studio_trials WHERE project=? AND id=?", (state["id"], identifier)).fetchone()
    if not found:
        raise LookupError("找不到本项目的试验")
    data = json.loads(found["result"])
    if data["revision"] != state["revision"] or data["blockers"]:
        raise Conflict("试验与当前项目存在差异或版本已变化，不能直接采用")
    key, ids = data["node"], data["scope"]
    # Replacing a local file does not create a Studio revision. Re-read the
    # pinned dependencies immediately before applying the isolated output.
    before = studio.store.get(state["id"], data["input_revision"])
    inputs = project_inputs(before, before["run"], studio.store.path.parent)
    current = provenance(key, inputs, ids)
    if current["files"] != data["provenance"]["files"] or validate_inputs(state, key, ids):
        raise Conflict("试验完成后，依赖文件或上游有效性已变化，请重新试验")
    merge_output(state, key, data["output"], ids)
    if problems := review_issues(state, key, ids):
        raise Conflict("试验结果未通过当前项目复核 · " + "、".join(dict.fromkeys(why for _, why in problems)))
    if key in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard"}:
        state["origins"][key] = ("mixed" if key == "storyboard" and len(data["scope"]) < state["settings"]["scene_count"]
                                 else "local")
    after_edit(state)
    return studio.store.save(state, f"采用 v{data['source_revision']} 离线试验 · {BY_ID[key].label}")
