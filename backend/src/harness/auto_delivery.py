"""One-shot permission for a waiting director to finish a local edit on an input event."""
from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from agents.finishing import pending_export_mode
from graphs.studio import DEPS
from harness.continuation import resume_plan
from harness.goals import LOCAL_POST_STEPS
from services.studio_edit import film_shots
from services.studio_runtime import Conflict, fingerprint


POST = LOCAL_POST_STEPS | {"asset_management"}


class Permission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)
    enabled: StrictBool
    receipt: str = Field(pattern="^[0-9a-f]{64}$")


def command(message: str) -> str:
    """Chat opens the permission review. A message alone never grants consent."""
    text = re.sub(r"\s+", "", message).strip("。！!")
    match = re.fullmatch(r"(?:请|请帮我|帮我)?(?P<action>开启|设置|取消|关闭|停止|禁用|不要|不再)?(?:本次|一次)?"
                         r"(?P<when>(?:素材|原片|材料|全部素材|审片|验收)?(?:全部)?(?:齐备|补齐|就绪|通过|确认)后)?"
                         r"自动(?:继续)?(?:本地)?(?:交付|导出)(?:一版)?(?:成片|mp4)?", text, re.I)
    if not match or not (match["action"] or match["when"]):
        return ""
    if match["action"] in {"取消", "关闭", "停止", "禁用", "不要", "不再"}:
        return "cancel"
    return "review"


def active(state):
    run = state.get("run") or {}
    grant = run.get("auto_delivery") or {}
    if (grant.get("revision") == state["revision"] and grant.get("project") == state["id"]
            and grant.get("run_id") == run.get("id")
            and grant.get("task_id") == (state.get("director_task") or {}).get("id")):
        return grant
    return None


def offer(state):
    """Only a waiting local MP4 can be armed. Exclude breakpoints, failures and rework."""
    run, task = state.get("run") or {}, state.get("director_task") or {}
    if (not task or task.get("id") != run.get("goal_id") or task["deliverable"] != "mp4"
            or task["status"] not in {"paused", "waiting_input"} or run["status"] != "paused"
            or run.get("return_to") or run.get("held") or task.get("rework")
            or "video_integration" not in run["pending"] or set(run["pending"]) - POST):
        return None
    plan = run["plan"]
    if (plan.get("pause_after") or plan.get("resume_scenes") or not task.get("blockers")
            or plan.get("real_images") or plan.get("real_video") or pending_export_mode(state) == "mock"):
        return None
    shots = film_shots(state)
    if not set(shots) <= set(task.get("delivery_shots", [])):
        return None
    choice = dict(task_id=task["id"], run_id=run["id"], shots=shots,
                  steps=[k for k in DEPS if k in POST and k in task["allowed_nodes"]],
                  mode=pending_export_mode(state), resolution=plan.get("export_resolution", "auto"),
                  enhance=bool(plan.get("export_enhance")), review=task.get("require_review", False),
                  voice_review=task.get("require_voice_review", False))
    grant = active(state)
    return dict(**choice, enabled=bool(grant), granted_at=grant.get("granted_at") if grant else None,
                receipt=fingerprint([state["id"], state["revision"], choice]))


def _plan(state):
    # Even a project that originally used a writer model can only resume the
    # explicitly local tail here. The full scope is rechecked again at dispatch.
    return resume_plan(state).model_copy(update={"use_llm": False})


def _waiting(state, blockers):
    detail = "。".join(blockers)
    state["director_task"].update(status="waiting_input", detail=detail, blockers=blockers)
    state["run"]["detail"] = detail


def configure(studio, project: str, request: Permission):
    state = studio.writable(project, request.revision)
    proposal = offer(state)
    if not proposal or proposal["receipt"] != request.receipt:
        raise Conflict("自动交付条件已变化，请重新核对当前任务")
    if proposal["enabled"] == request.enabled:
        raise ValueError("本次自动交付设置没有变化")
    run = state["run"]
    if not request.enabled:
        run.pop("auto_delivery", None)
        return studio.store.save(state, "取消本次就绪后自动交付")
    preview = studio.preview(state, _plan(state))
    if preview["errors"]:
        raise ValueError("。".join(preview["errors"]))
    if not preview["goal"]["blockers"]:
        raise ValueError("当前素材已就绪，请直接预览剩余步骤")
    run["auto_delivery"] = dict(proposal, project=project, revision=state["revision"] + 1,
                                granted_at=state["revision"] + 1)
    _waiting(state, preview["goal"]["blockers"])
    return studio.store.save(state, "已确认 · 素材齐备后自动交付一版本地 MP4")


def retain(state):
    """Only called for explicitly supported inputs. Other writes expire the permission."""
    if grant := active(state):
        grant["revision"] += 1
        return True
    return False


def _eligible(state, plan, estimate, grant):
    proposal = offer(state)
    task = state.get("director_task") or {}
    if (not proposal or grant["revision"] != state["revision"] or grant["project"] != state["id"]
            or any(proposal[k] != grant.get(k) for k in proposal if k not in {"receipt", "enabled", "granted_at"})):
        return False
    return (plan == _plan(state) and not plan.use_llm and not plan.real_images and not plan.real_video
            and not estimate["real_media"] and not estimate["max_text_requests"] and not estimate["after_pause"]
            and not estimate.get("held") and not estimate["errors"] and not estimate["goal"]["blockers"]
            and "video_integration" in estimate["scopes"]
            and all(k in grant["steps"] and set(ids) <= set(task["authorized"].get(k, []))
                    for k, ids in estimate["scopes"].items()))


def verify_dispatch(state, plan, estimate, grant):
    if not _eligible(state, plan, estimate, grant):
        raise Conflict("自动交付范围或输入已变化，请手动预览剩余步骤")
    return grant["granted_at"]


def save_input(studio, state, label, *, shots=(), manual=False):
    """Save the input first. A race or failed preflight must never lose the user's work."""
    grant = active(state)
    if not offer(state):
        return studio.store.save(state, label)
    if grant and (manual or not set(shots) <= set(grant["shots"])):
        grant = None
        label += " · 改为手动预览，取消自动交付"
    # Re-evaluate human approval, missing files and scope on the new inputs.
    try:
        plan = _plan(state)
        check = studio.preview(state, plan)
    except (ValueError, Conflict, OSError):
        return studio.store.save(state, label + (" · 自动交付已停止，请重新预览" if grant else ""))
    if not grant:
        # Keep the manual resume flow intact, but don't offer to wait for
        # inputs that have already arrived.
        state["director_task"]["blockers"] = check["goal"]["blockers"]
        return studio.store.save(state, label)
    if check["goal"]["blockers"] and not check["errors"]:
        retain(state)
        _waiting(state, check["goal"]["blockers"])
        return studio.store.save(state, label)
    if not _eligible(state, plan, check, grant):
        return studio.store.save(state, label + " · 自动交付已停止，请重新预览")
    # Consume the grant in the same transaction as the final input. If the
    # process exits before dispatch, a later edit cannot reuse this permission.
    saved = studio.store.save(state, label)
    try:
        return studio.start(state["id"], _plan(saved), auto_grant=dict(grant, revision=saved["revision"]))
    except (ValueError, Conflict, OSError):
        # A concurrent edit or a changed gate wins. Do not implicitly retry.
        latest = studio.get(state["id"])
        if latest["revision"] == saved["revision"]:
            try:
                return studio.store.save(saved, "已保留输入，自动交付条件变化，请重新预览")
            except Conflict:
                return studio.get(state["id"])
        return latest
