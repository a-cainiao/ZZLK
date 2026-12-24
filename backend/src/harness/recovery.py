"""Reconcile a durable receipt. Recovery never calls a generation endpoint."""
from __future__ import annotations

from services.media import get_media_service
from services.media_policy import media_session
from services.project_media import media_path
from services.shot_design import PAIR, first_frame_context, media_input_context
from services.studio_assets import read_reference
from services.studio_artwork import ArtworkOrder
from services.studio_review import checksum, verify_clip_hash
from services.studio_runtime import Operation
from services.studio_store import Conflict
from harness.studio import after_edit, merge_output


def _video(root, project, op, runtime):
    spec = op["spec"]
    if op["files"]:
        clip = dict(video_url=op["files"][0], task_id=op["external_id"], usage_fen=op["actual"], **op["clip_result"])
    else:
        if not op["external_id"]:
            raise ValueError("未收到供应商任务号，不能自动重提。请先核对供应商后台")
        with media_session(mock=False, studio=(root, project, spec["ratio"]), approved={}):
            clip = get_media_service().recover_studio_clip(op["external_id"], spec)
    key = clip["video_url"].removeprefix("studio-clip://")
    digest = checksum(media_path(root, project, key))
    verify_clip_hash(clip, digest)
    clip["sha256"] = digest
    if not op["files"]:
        # Persist this receipt independently of the creative checkpoint. A later
        # retry reads these exact bytes even if the provider URL has expired.
        original = Operation(runtime, op["job"], op["step"], op["scene"])
        original.saved(clip["video_url"], clip.get("usage_fen"), clip_result=clip)
    return clip


def _same_shot(state, op):
    run = state.get("run") or {}
    i, step = op["scene"], op["step"]
    if (not i or run.get("id") != op["job"] or i not in run.get("remaining", {}).get(step, [])
            or i not in state["valid"].get("storyboard", [])
            or i in state.get("locks", {}).get(step, [])
            or i in state.get("locks", {}).get("video_generation", [])):
        return False
    dispatched = run.get("dispatched_inputs", {}).get(step, {})
    if str(i) not in dispatched:
        # Old checkpoints only recorded whether anything was edited.
        return not run.get("edited")
    previous = dispatched[str(i)]
    return bool(previous and previous == media_input_context(state, step, i))


def partial_first(state, op):
    """Only an incomplete two-frame request can pin a first frame for resumption."""
    spec = op["spec"]
    if (op["status"] == "unknown" and op["step"] == "generate_ref_images" and op["kind"] == "image"
            and spec.get("mode") == PAIR and not spec.get("reuse_first_url") and len(op["files"]) == 1
            and _same_shot(state, op) and first_frame_context(state, op["scene"])):
        return op["files"][0].removeprefix("studio-reference://")
    return None


def _image_candidate(state, root, op):
    """A tail-only order returns one image. Never show it in the first-frame slot."""
    keys = [url.removeprefix("studio-reference://") for url in op["files"]]
    candidate = dict(scene_index=op["scene"], keys=keys, operation=op["id"])
    if first := op["spec"].get("reuse_first_url"):
        key = first.removeprefix("studio-reference://")
        try:
            read_reference(root, state["id"], key)
        except ValueError:
            candidate["tail_only"] = True
        else:
            keys.insert(0, key)
    return candidate


def _recover(state, root, op, runtime):
    project, spec, i = state["id"], op["spec"], op["scene"]
    if op["kind"] == "video":
        clip = _video(root, project, op, runtime)
        op.update(files=[clip["video_url"]], actual=clip.get("usage_fen"), status="stored")
        if _same_shot(state, op):
            shots = state["outputs"]["storyboard"]
            frames = next(row for row in state["outputs"]["generate_ref_images"] if row["scene_index"] == i)
            row = dict(scene_index=i, description=shots[i-1]["description"], duration=spec["duration"],
                       source_duration=spec["request_duration"], source="generated", frame_mode=spec["mode"],
                       video_spec=spec, reference_urls=frames.get("reference_urls", []),
                       asset_versions=[{key: a.get(key) for key in ("id", "name", "version")}
                                       for a in frames.get("bindings", [])],
                       generation_metadata={**{k: v for k, v in clip.items() if k != "video_url"}, "recovered": True},
                       video_url=clip["video_url"], sha256=clip["sha256"])
        else:
            candidate = spec if not i else dict(
                action=f"取回原第 {i} 镜片段", duration=spec["request_duration"], ratio=spec["ratio"],
                model=spec["model"], resolution=spec["resolution"], items=[], references=[],
                estimate=spec, prompt="", card_ids=[])
            state.setdefault("asset_clips", []).append({**candidate, **clip, "clip_id": op["id"] if i else op["job"],
                                                        "recovered_from": op["id"]})
            return "已将原片保存到素材画布，当前镜头保持不变"
    else:
        files = op["files"]
        if not files:
            raise ValueError("没有已保存的图片，请先核对原请求的计费状态")
        keys = [url.removeprefix("studio-reference://") for url in files]
        for key in keys:
            read_reference(root, project, key)
        if op["step"] == "asset_image":
            order = ArtworkOrder.model_validate(spec)
            state.setdefault("artwork_candidates", []).append({
                **spec, "key": keys[0], "references": order.references, "recovered_from": op["id"]})
            return "已取回素材候选图，请检查后按需采用"
        candidate = _image_candidate(state, root, op)
        if candidate.get("tail_only") or not _same_shot(state, op):
            state.setdefault("recovered_frames", []).append(candidate)
            if candidate.get("tail_only"):
                return "原首帧不可用，尾帧已保存到候选区，请先核对首帧"
            return "原分镜已变化，图片已保留到候选区，未覆盖当前镜头"
        urls = ["studio-reference://" + key for key in candidate["keys"]]
        binding = next(a for a in state["outputs"]["asset_binding"] if a["scene_index"] == i)
        row = dict(scene_index=i, description=state["outputs"]["storyboard"][i-1]["description"],
                   first_frame_url=urls[0], last_frame_url=urls[1] if len(urls) > 1 else None,
                   reference_urls=urls, bindings=binding["assets"], generation_metadata={"recovered": True})
    merge_output(state, op["step"], [row], [i])
    after_edit(state, op["step"], i)
    return f"已按原提交恢复第 {i} 镜，无需重复请求"


def reconcile_operation(studio, project, operation, request):
    state = studio.writable(project, request.revision)
    with studio.runtime.recovery_lease(project):
        if studio.store.get(project)["revision"] != request.revision:
            raise Conflict("项目已变化，请刷新后重新核对原任务")
        return _settle(studio, state, operation, request)


def _settle(studio, state, operation, request):
    project = state["id"]
    op = studio.runtime.find(project, operation)
    decision, note, actual = request.action, request.note.strip(), request.actual_fen
    allow_cost = (op["status"] == "done" and op["kind"] == "video" and op["actual"] is None
                  and decision == "charged" and actual is not None)
    if op["status"] not in {"submitted", "stored", "unknown"} and not allow_cost:
        raise Conflict("当前状态不需要核对，请刷新")
    if request.keep_first:
        first = partial_first(state, op)
        if decision != "charged" or not first:
            raise ValueError("只有已核对计费且分镜与绑定未变化的未完成首尾帧请求可以沿用首帧")
        read_reference(studio.store.path.parent, project, first)
        run = state["run"]
        run.setdefault("retained_candidates", {})[str(op["scene"])] = dict(
            operation=operation, url=op["files"][0], context=first_frame_context(state, op["scene"]))
        run.update(status="paused", active=[], detail=f"已保留第 {op['scene']} 镜首帧，继续时仅为该镜补尾帧")
    if decision == "recover":
        if op["status"] == "unknown":
            raise ValueError("提交状态不明，请先核对账单，禁止自动重新生成")
        if op["step"] in {"canvas_image", "canvas_video"}:
            from services.canvas_generation import result_asset
            from services.canvas_orders import Order
            order = Order.model_validate(op["spec"])
            root = studio.store.path.parent
            if op["kind"] == "video":
                clip = _video(root, project, op, studio.runtime)
                uri = clip["video_url"]
                asset = result_asset(order, uri, clip)
            else:
                if not op["files"]:
                    raise ValueError("原图尚未保存，请核对计费记录")
                uri = op["files"][0]
                read_reference(root, project, uri.removeprefix("studio-reference://"))
                asset = result_asset(order, uri, {})
            with studio.runtime.db(write=True) as db:
                studio.runtime.check_owner(db, project)
                studio.runtime.resolve(db, project, operation, "done", "已取回原画布任务", None, [uri], "stored")
                studio.store.canvas.add(db, project, asset)
                db.execute("UPDATE canvas_runs SET status='success',detail='已取回原任务' WHERE job=?", (op["job"],))
            return state
        note = _recover(state, studio.store.path.parent, op, studio.runtime)
        actual, decision = op["actual"], "done"
    else:
        if not note:
            raise ValueError("请记录核对依据，不要填写密钥或链接")
        if actual is not None and (decision != "charged" or op["kind"] != "video"):
            raise ValueError("只有视频已计费时可以记录实际金额")
        if decision == "released" and (op["files"] or op["actual"]):
            raise ValueError("该操作已有返回结果或用量，不能释放已使用的额度")
        if decision == "charged" and op["kind"] == "image" and op["scene"] and op["files"]:
            # A response can contain only the first of two frames. Keep it for
            # manual selection without promoting an incomplete pair to 07.
            candidate = _image_candidate(state, studio.store.path.parent, op)
            state.setdefault("recovered_frames", []).append(candidate)
    if (state.get("artwork") or {}).get("id") == op["job"]:
        state["artwork"].update(status="success" if decision == "done" else "failed", detail=note)
    task = state.get("director_task")
    # Standalone asset jobs can share the current budget, but their receipt
    # must not clear a paused production's failure or replace its next action.
    if task and task["id"] == op["goal"] and op["scene"] and not allow_cost:
        for finding in task["findings"]:
            if finding["action"] == "reconcile" and finding["node"] == op["step"] and not finding.get("resolved"):
                finding["resolved"] = request.revision + 1
        if task["status"] in {"reconcile", "paused", "failed"}:
            task.update(status="paused", detail=state["run"]["detail"] if request.keep_first else
                        "原请求已核对，继续时将重新预览剩余步骤")
    label = {"done": "取回原任务", "charged": "已核对计费", "released": "已核对未计费"}[decision]
    return studio.store.save(state, label, resolution=(operation, decision, note, actual, op["files"], op["status"]),
                             finish=True)
