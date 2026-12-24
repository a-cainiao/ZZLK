"""Single-card jobs share Studio's leases and cost ledger, never its production outputs."""
from __future__ import annotations

from uuid import uuid4

from agents.project_review import memory_conflicts
from harness.goals import asset_budget
from services.canvas_generation import compile_card, generate
from services.canvas_orders import Order, Request
from services.canvas_render import validate_frames
from services.canvas_store import Document, now
from services.canvas_tools import tool_for
from services.studio_generation import sign_preview, verify_signature
from services.studio_models import rack
from services.studio_runtime import Conflict


def _prepare(studio, project: str, request: Request):
    state = studio.store.get(project)
    store = studio.store.canvas
    with studio.runtime.db() as db:
        db.execute("BEGIN")
        data = store.read(db, project, state["title"])
        if request.revision != data["revision"]:
            raise Conflict("画布已更改，请保存并重新预览")
        doc = Document.model_validate(data["document"])
        assets = {edge.asset_id: store.asset(db, project, edge.asset_id) for edge in doc.edges
                  if edge.target == request.node_id and edge.asset_id}
    order, issues = compile_card(state, request, doc, assets, studio.store.path.parent)
    goal, limits = asset_budget(state) if order.real else (None, {})
    if order.real:
        step = "video_generation" if order.kind == "video" else "generate_ref_images"
        issues.extend(memory_conflicts(state, {step: [0]}))
    return order, issues, goal, limits


def preview(studio, project: str, request: Request):
    order, issues, goal, limits = _prepare(studio, project, request)
    charges = [order.charge()] if order.real else []
    report = studio.runtime.report(project, charges, goal, limits)
    issues.extend(report["errors"])
    return dict(**order.model_dump(exclude={"references", "digests"}), models_revision=rack.revision,
                errors=issues, budgets=report["budgets"], confirmation="" if issues else sign_preview(project, order))


def _duplicate(db, project, request):
    row = db.execute("SELECT plan FROM canvas_runs WHERE project=? AND id=?", (project, request.request_id)).fetchone()
    if not row:
        return False
    order = Order.model_validate_json(row[0])
    if order.model_dump(include=set(Request.model_fields)) != request.model_dump():
        raise Conflict("该提交编号已经使用，请重新预览")
    return True


def start(studio, project: str, request: Request, confirmation: str, frames: list[bytes] | None = None):
    with studio.runtime.db() as db:
        if _duplicate(db, project, request):
            return {"id": request.request_id}
    order, issues, goal, limits = _prepare(studio, project, request)
    if issues:
        raise ValueError("。".join(issues))
    verify_signature(project, order, confirmation, error="任务配置或确认已过期，请重新预览本次操作")
    tool = tool_for(order.tool, order.tool_version)
    if tool.transport in {"browser.frames", "browser.still"}:
        count = order.fps * order.duration if tool.transport == "browser.frames" else 1
        validate_frames(frames or [], order.ratio, count)
    elif frames is not None:
        raise ValueError("当前工具不接收渲染帧")
    job = uuid4().hex
    with studio.runtime.db(write=True) as db:
        if _duplicate(db, project, request):
            return {"id": request.request_id}
        if db.execute("SELECT 1 FROM canvas_media WHERE project=? AND id=?",
                      (project, request.request_id)).fetchone():
            raise Conflict("该任务编号已被已有版本占用，请重新预览")
        head = db.execute("SELECT max(revision) FROM revisions WHERE project=?", (project,)).fetchone()[0]
        doc = db.execute("SELECT revision FROM canvas_documents WHERE project=?", (project,)).fetchone()
        if head != order.project_revision or not doc or doc[0] != order.revision:
            raise Conflict("输入已发生变化，请重新预览")
        studio.runtime.claim(db, project, job, [order.charge()] if order.real else [], goal, limits)
        db.execute("INSERT INTO canvas_runs VALUES (?,?,?,?,?,'running','',?)",
                   (project, order.request_id, job, order.node_id, order.model_dump_json(), now()))

    _dispatch(studio, project, job, order, frames=frames)
    return {"id": request.request_id}


def recover(studio, project: str, identifier: str):
    """Reattach to an accepted local job. This code path cannot enqueue a new prompt."""
    job = uuid4().hex
    with studio.runtime.db(write=True) as db:
        row = db.execute("""SELECT r.plan, r.status, c.prompt_id FROM canvas_runs r
            JOIN canvas_receipts c ON r.id=c.run AND r.project=c.project
            WHERE r.project=? AND r.id=?""", (project, identifier)).fetchone()
        if not row or not row["prompt_id"]:
            raise LookupError("找不到本项目的本机任务回执")
        if row["status"] == "success":
            return {"id": identifier}
        order = Order.model_validate_json(row["plan"])
        if order.real or not order.target:
            raise ValueError("此任务不支持本机取回")
        tool_for(order.tool, order.tool_version)
        studio.runtime.claim(db, project, job, [])
        db.execute("""UPDATE canvas_runs SET job=?,status='running',detail='正在核对本机回执'
                      WHERE project=? AND id=?""", (job, project, identifier))
    _dispatch(studio, project, job, order, receipt=row["prompt_id"])
    return {"id": identifier}


def _dispatch(studio, project, job, order, *, frames=None, receipt=""):
    resource = "gpu" if order.target else tool_for(order.tool, order.tool_version).resource or order.kind

    def record(code):
        with studio.runtime.db(write=True) as db:
            db.execute("INSERT INTO canvas_receipts VALUES (?,?,?)", (project, order.request_id, code))

    def execute():
        runtime = studio.runtime
        try:
            with runtime.dispatch(job, "canvas_" + order.kind, 0, resource):
                args = (studio.store.path.parent, project, order)
                if order.target:
                    asset = generate(*args, record=record, receipt=receipt)
                else:
                    asset = generate(*args) if frames is None else generate(*args, frames)
            with runtime.db(write=True) as db:
                runtime.check_owner(db, project)
                studio.store.canvas.add(db, project, asset)
                if order.real:
                    runtime.mark_done(db, job, "canvas_" + order.kind, 0)
                db.execute("UPDATE canvas_runs SET status='success',detail=? WHERE job=?",
                           ("已取回本机结果" if receipt else "", job))
                runtime.release(db, job)
        except Exception as exc:
            message = str(exc)[:320] if isinstance(exc, (ValueError, Conflict)) else "生成未完成，请核对任务记录"
            with runtime.db(write=True) as db:
                db.execute("""UPDATE canvas_runs SET status='failed',detail=?
                              WHERE job=? AND status='running'""", (message, job))
                # Readers must observe the failure and its recovery action together.
                runtime.release(db, job)

    studio.submit_canvas(project, job, resource, execute)
