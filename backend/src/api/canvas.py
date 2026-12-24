"""Independent canvas entry points, scoped to an existing Studio project."""
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from api import studio as api
from graphs.studio import Settings
from harness import canvas, canvas_edit
from services import comfy_templates
from services.canvas_orders import Request as RunRequest
from services.canvas_render import FRAMES, MAX_FRAME, MAX_UPLOAD
from services.canvas_store import Asset, CanvasArchive, CanvasModel, Change, Document, Layout, LayoutChange, now
from services.canvas_tools import TOOLS
from services.project_media import MAX_CLIP_SIZE, clip_digest, import_clip, media_available, media_path
from services.studio_assets import CardID, MAX_IMAGE_SIZE, read_reference, save_image
from services.studio_runtime import Conflict

router = APIRouter(prefix="/studio", route_class=api.StudioRoute)
BASE = "/projects/{project}/canvas"


@router.get("/canvas-tools")
def tools():
    targets, issue = comfy_templates.catalog()
    items = []
    for tool in TOOLS.values():
        item = tool.describe()
        if tool.executor == "media":
            item.update(targets=[t for t in targets if t["kind"] == tool.output], target_issue=issue)
        items.append(item)
    return items


@router.post("/canvases")
def create():
    title = "未命名画布"
    empty = CanvasArchive(document=Document(title=title), layout=Layout(), assets=[])
    state = api.studio.store.create(title, Settings(user_request=title), canvas=empty)
    return {"id": state["id"]}


@router.get("/canvases")
def recent():
    return api.studio.store.canvas.recent()


@router.get(BASE)
def load(project: str):
    store = api.studio.store
    state = store.get(project)
    return dict(**store.canvas.load(project, state["title"]), project=project, project_revision=state["revision"])


@router.patch(BASE)
def update(project: str, change: Change):
    store = api.studio.store
    return store.canvas.save(project, store.get(project)["title"], change)


@router.patch(BASE + "/layout")
def layout(project: str, change: LayoutChange):
    store = api.studio.store
    return store.canvas.save(project, store.get(project)["title"], change)


@router.get(BASE + "/history")
def history(project: str):
    store = api.studio.store
    store.get(project)
    with store.runtime.db() as db:
        db.execute("BEGIN")
        return store.canvas.history(db, project)


@router.get(BASE + "/edit")
def edit_summary(project: str):
    return canvas_edit.summary(api.studio.store.get(project))


@router.post(BASE + "/edit/preview")
def preview_edit(project: str, request: canvas_edit.Edit):
    return canvas_edit.preview(api.studio, project, request)


@router.post(BASE + "/edit/apply")
def apply_edit(project: str, request: canvas_edit.Edit, x_studio_confirm: str = Header(default="")):
    return canvas_edit.apply(api.studio, project, request, x_studio_confirm)


@router.post(BASE + "/preview")
def preview(project: str, request: RunRequest):
    return canvas.preview(api.studio, project, request)


@router.post(BASE + "/run")
def run(project: str, request: RunRequest, x_studio_confirm: str = Header(default="")):
    # Use the same protected preview/run suffixes as StudioRoute.
    return canvas.start(api.studio, project, request, x_studio_confirm)


@router.post(BASE + "/runs/{identifier}/recover/run")
def recover(project: str, identifier: CardID):
    return canvas.recover(api.studio, project, identifier)


@router.post(BASE + "/frames/run")
async def render(project: str, request: Request, x_studio_confirm: str = Header(default="")):
    size = request.headers.get("content-length", "")
    if not size.isdigit() or len(size) > 10 or int(size) > MAX_UPLOAD + 128 * 1024:
        raise HTTPException(413, "渲染帧合计最多 24 MiB")
    async with request.form(max_files=FRAMES, max_fields=1) as form:
        payload = form.get("request")
        files = form.getlist("frame")
        if not isinstance(payload, str) or not files or any(
                not getattr(f, "filename", "") or f.size > MAX_FRAME for f in files):
            raise ValueError("请使用画布编辑器提交完整的渲染帧")
        plan = RunRequest.model_validate_json(payload)
        frames = [await f.read() for f in files]
    return await run_in_threadpool(canvas.start, api.studio, project, plan, x_studio_confirm, frames)


def _add(project, asset):
    store = api.studio.store
    with store.runtime.db(write=True) as db:
        store.canvas.add(db, project, asset)
    return asset


def _upload(project, node_id, upload):
    root = api.studio.store.path.parent
    name = Path(upload.filename.replace("\\", "/")).name
    base = dict(id=uuid4().hex, created=now(), node_id=node_id, origin="uploaded", name=name[:160])
    if Path(name).suffix.lower() in {".mov", ".mp4", ".mkv", ".webm"}:
        try:
            clip = import_clip(root, project, upload.file, name, None, 0)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        key = clip["video_url"].removeprefix("studio-clip://")
        asset = Asset(**base, kind="video", key=key, sha256=clip["sha256"], duration=clip["duration"], size=clip["size"])
    else:
        info = save_image(root, project, upload.file.read(MAX_IMAGE_SIZE + 1))
        asset = Asset(**base, kind="image", key=info["key"])
    return _add(project, asset)


@router.post(BASE + "/media")
async def upload(project: str, node_id: CardID, request: Request):
    store = api.studio.store
    store.get(project)
    store.canvas.check_upload_target(project, node_id)
    size = request.headers.get("content-length", "")
    if not size.isdigit() or len(size) > 10 or int(size) > MAX_CLIP_SIZE + 8192:
        raise HTTPException(413, "单个文件最大 256 MiB，图片最大 12 MiB")
    async with request.form(max_files=1, max_fields=0) as form:
        file = form.get("file")
        if not getattr(file, "filename", ""):
            raise ValueError("请选择图片或视频文件")
        return await run_in_threadpool(_upload, project, node_id, file)


@router.get(BASE + "/media/{identifier}")
def media(project: str, identifier: CardID, download: bool = False):
    store = api.studio.store
    root = store.path.parent
    with store.runtime.db() as db:
        asset = store.canvas.asset(db, project, identifier)
    if asset.origin == "mock":
        raise HTTPException(404, "模拟结果没有可下载的媒体文件")
    if asset.kind == "image":
        return api.image_reference(project, asset.key)
    if not media_available(root, project, asset.key, sha256=asset.sha256):
        raise Conflict("画布原片缺失或已变化，请重新导入")
    path = media_path(root, project, asset.key)
    return FileResponse(path, filename=path.name if download else None,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"})


def _library(state):
    """Only expose files referenced by the same project's saved Studio state."""
    items = {}
    for card in state["assets"]:
        for ref in card["references"]:
            items[ref["key"]] = dict(name=card["name"], kind="image")
    for frame in state["outputs"].get("generate_ref_images", []):
        for field, label in (("first_frame_url", "首帧"), ("last_frame_url", "尾帧")):
            uri = frame.get(field) or ""
            if uri.startswith("studio-reference://"):
                items.setdefault(uri.removeprefix("studio-reference://"),
                                 dict(name=f"镜头 {frame['scene_index']} · {label}", kind="image"))
    for row in [*state.get("asset_clips", []), *state.get("video_versions", []),
                *state["outputs"].get("video_generation", [])]:
        uri = row.get("video_url", "")
        if uri.startswith("studio-clip://"):
            key = uri.removeprefix("studio-clip://")
            name = row.get("action") or row.get("description") or "项目原片"
            items[key] = dict(name=str(name)[:160], kind="video", row=row)
    return items


@router.get(BASE + "/library")
def library(project: str):
    return [dict(key=key, name=item["name"], kind=item["kind"])
            for key, item in _library(api.studio.store.get(project)).items()]


class Reference(CanvasModel):
    node_id: CardID
    key: str = Field(max_length=80)


@router.post(BASE + "/library")
def reference(project: str, request: Reference):
    store = api.studio.store
    source = _library(store.get(project)).get(request.key)
    store.canvas.check_upload_target(project, request.node_id)
    if not source:
        raise ValueError("素材已不在本项目中，请刷新素材库")
    extra = {}
    if source["kind"] == "image":
        read_reference(store.path.parent, project, request.key)
    else:
        row = source["row"]
        digest = clip_digest(store.path.parent, project, row, fresh=True)
        if not digest:
            raise ValueError("原片文件缺失或已变化，请核对项目文件")
        extra = dict(sha256=digest, duration=row.get("source_duration") or row.get("duration"))
    return _add(project, Asset(id=uuid4().hex, created=now(), node_id=request.node_id, origin="studio",
                               kind=source["kind"], name=source["name"], key=request.key, **extra))
