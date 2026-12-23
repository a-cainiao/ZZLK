"""Partition a paused run without changing its authorizations or pricing later work."""
from __future__ import annotations

from agents.finishing import pending_export_mode
from graphs.studio import BY_ID, DEPS, Plan, ancestors


def resume_plan(state: dict, scene_indexes: list[int] | None = None, nodes: list[str] | None = None) -> Plan:
    """Carry forward the original instructions, never a previous temporary selection."""
    run = state["run"]
    if not run or not run["pending"] or run["status"] not in ("paused", "failed"):
        raise ValueError("当前没有可继续的任务")
    if nodes and scene_indexes is None:
        allowed = run["plan"].get("scene_indexes")
        ids = {i for key in nodes for i in run["remaining"].get(key, []) if i}
        scene_indexes = sorted(ids.intersection(allowed) if allowed else ids)
        if not scene_indexes:
            raise ValueError("所选步骤没有逐镜待办，请从原任务的 06–11 步中选择")
    task = state.get("director_task") or {}
    export = pending_export_mode(state)
    speech = run["plan"].get("local_speech", False) or task.get("boundaries", {}).get("local_speech", False)
    return Plan.model_validate({**run["plan"], "revision": state["revision"], "nodes": run["pending"],
                               "resume_id": run["id"], "resume_scenes": scene_indexes, "resume_nodes": nodes,
                               "pause_after": "", "message": "", "reply": "", "changes": [],
                               "real_images": run["plan"].get("real_images", False) and "generate_ref_images" in run["pending"],
                               "real_video": run["plan"].get("real_video", False) and "video_generation" in run["pending"],
                               "local_speech": speech and "voiceover" in run["pending"],
                               "export_mode": export if "video_integration" in run["pending"] else "mock"})


def held_work(state: dict, plan: Plan) -> dict[str, list[int]]:
    """The filter can only narrow work after the coherent storyboard is complete."""
    if not plan.resume_scenes:
        return {}
    run = state["run"]
    expected = resume_plan(state, plan.resume_scenes, plan.resume_nodes)
    if plan != expected.model_copy(update={"pause_after": plan.pause_after}):
        raise ValueError("按镜头继续仅可缩小本轮范围或设置断点，请保留原任务的其余设置")
    if any(k in run["pending"] for k in ("brief", "outline_gen", "story_gen", "key_elements", "storyboard")):
        raise ValueError("请先完成分镜设计，再按镜头继续原任务")
    chosen = set(plan.resume_scenes)
    keys = plan.resume_nodes or run["pending"]
    available = {i for key in keys for i in run["remaining"][key] if i}
    if unavailable := sorted(chosen - available):
        raise ValueError("第 " + "、".join(map(str, unavailable)) + " 镜没有可继续的逐镜步骤，请核对原任务范围")
    if plan.resume_nodes:
        # A valid older result cannot satisfy a planned upstream replacement.
        for key in keys:
            selected = chosen.intersection(run["remaining"][key])
            if not selected:
                raise ValueError(f"所选镜头没有待执行的{BY_ID[key].label}，请重新选择步骤")
            for parent in run["pending"]:
                if parent in keys or parent not in ancestors(key):
                    continue
                if waiting := sorted(selected.intersection(run["remaining"][parent])):
                    shots = "、".join(map(str, waiting))
                    raise ValueError(f"第 {shots} 镜的{BY_ID[key].label}还需先完成{BY_ID[parent].label}，请同时选中上游或分批执行")
    # Project-scoped nodes use [0]. They must wait for the full cut even if
    # this batch is the last missing shot or valid prior outputs already exist.
    return {k: rest for k in run["pending"]
            if (rest := sorted(set(run["remaining"][k]) - (chosen if k in keys else set())))}


def rejoin(run: dict) -> None:
    """Finish, failure and lease recovery all put untouched work back exactly once."""
    held = run.pop("held", None)
    if not held:
        return
    for key, ids in held.items():
        run["remaining"][key] = sorted(set(run["remaining"].get(key, [])) | set(ids))
    run["pending"] = [k for k in DEPS if run["remaining"].get(k)]
    run["edited"] = True
    if run["status"] == "success":
        shots = "、".join(map(str, run["plan"]["resume_scenes"]))
        run.update(status="paused", active=[], detail=f"已完成第 {shots} 镜本轮任务，剩余 {len(run['pending'])} 步")
