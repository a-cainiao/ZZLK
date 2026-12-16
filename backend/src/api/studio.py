"""HTTP API for the conversational director and the workflow editor."""
import hmac
import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, StrictInt, ValidationError

from agents.director import library_command, plan_message
from agents import video_planning
from agents.project_design import DesignRequest, design_parameters
from agents.project_review import assess, memory_command
from graphs.studio import BY_ID, STEPS, Plan, Settings
from harness.studio import Harness, after_edit, apply_settings, edit, invalidate, merge_output, preview, protected, status, trace
from services.project_media import MAX_CLIP_SIZE, MAX_MUSIC_SIZE, import_clip, media_path, music_path, playback_copy, save_music
from services.continuity import CrossShotReference, assign_reference
from services.asset_matching import asset_plan, suggest_links
from services.shot_design import MAX_IMAGES_PER_RUN, MAX_SHOTS, FrameMode, Strategy, changed_assignments, element_catalog, shot_design
from services.llm_types import LLMProviderError, LLMStructuredParseError
from services.local_edit import subtitle_file
from services.studio_artwork import GUIDE_PARTS, ArtworkRequest, DesignGuide, artwork_preview, save_guides
from services.asset_video import ClipRequest, clip_preview
from services.video_cost import video_catalog
from services.studio_assets import AssetDraft, CardID, MAX_IMAGE_SIZE, copy_cards, reference_path, save_image, update_cards
from services.studio_generation import media_capabilities
from services.studio_models import PROVIDERS, Probe, Sample, Update, rack, text_profile
from services.studio_usage import capture_calls
from services.studio_vault import VaultError
from services.studio_store import Conflict, StudioStore
from settings import PROJECT_ROOT, get_settings


def _local(request: Request) -> bool:
    expected = os.environ.get("STUDIO_LOCAL_SESSION", "")
    supplied = request.headers.get("x-studio-local", "")
    return bool(expected and supplied.isascii() and hmac.compare_digest(expected, supplied)
                and request.client and request.client.host in {"127.0.0.1", "::1"})


class StudioRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def response(request):
            protected = request.url.path.startswith("/studio/models")
            dispatch = (request.method == "POST" and request.url.path.rsplit("/", 1)[-1] in
                        {"chat", "run", "resume", "resume-preview", "preview", "project-design"})
            try:
                operation = rack.operation(request.headers.get("x-studio-models", "")) if dispatch else nullcontext()
                with operation:
                    # The local launcher never lends its interactive account to external API clients.
                    if (protected or (dispatch and rack.active)) and not _local(request):
                        raise HTTPException(403, "请通过本机启动脚本提供的工作台地址访问模型设置。")
                    result = await handle(request)
                if protected:
                    result.headers["Cache-Control"] = "no-store"
                return result
            except VaultError as exc:
                raise HTTPException(503, str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except Conflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except LLMStructuredParseError as exc:
                raise HTTPException(502, "导演模型返回格式异常，未执行步骤。请调整指令或切换为本地规划。") from exc
            except LLMProviderError as exc:
                raise HTTPException(502, "文本模型请求失败，请检查连接与本地模型配置") from exc
            except ValidationError as exc:
                raise HTTPException(422, exc.errors()[0]["msg"]) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        return response


router = APIRouter(prefix="/studio", route_class=StudioRoute)
studio = Harness(StudioStore(Path(os.getenv("STUDIO_DB", PROJECT_ROOT / "runtime" / "studio.sqlite3"))))


class Project(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    settings: Settings = Field(default_factory=Settings)


class Message(BaseModel):
    revision: int
    message: str = Field(min_length=1, max_length=4000)
    use_llm: bool = False
    selected_nodes: list[str] = Field(default_factory=list, max_length=len(STEPS))
    selected_shots: list[int] = Field(default_factory=list, max_length=60)


class Edit(BaseModel):
    revision: int
    value: Any
    frame_mode: Strategy | None = None
    frame_overrides: dict[int, FrameMode] | None = None


class Revision(BaseModel):
    revision: int


class Lock(Revision):
    node: Literal["generate_ref_images", "video_generation"]
    scene_index: int = Field(ge=1, le=60)
    locked: bool


class AdoptVideo(Revision):
    scene_index: int = Field(ge=1, le=MAX_SHOTS)
    version_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ImportFrames(Revision):
    scene_index: int = Field(ge=1, le=60)
    first: str
    last: str = ""


class ReviewFrames(Revision):
    scene_indexes: list[StrictInt] = Field(min_length=1, max_length=MAX_SHOTS)


class AssetUpdate(Revision):
    card: AssetDraft
    remove: bool = False
    guides: list[DesignGuide] | None = Field(default=None, max_length=14)


class CollectAssets(Revision):
    element_ids: list[str] = Field(min_length=1, max_length=80)


class MatchAssets(Revision):
    action: str = Field(min_length=1, max_length=1600)


class CopyAssets(Revision):
    source: CardID
    source_revision: int = Field(ge=0)
    card_ids: list[CardID] = Field(min_length=1, max_length=80)


class ParameterChange(Revision):
    settings: Settings


def _llm_enabled():
    if rack.active:
        return bool(rack.active.text)
    if os.getenv("STUDIO_ENABLE_LLM", "").lower() not in {"1", "true"}:
        return False
    llm = get_settings().llm
    return llm.provider != "mock" and bool(llm.api_key)


def _guard(use_llm):
    if use_llm and not _llm_enabled():
        raise ValueError("此环境未开放真实文本模型")


def _view(state):
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    shots = shot_design(state)
    return {**state, "status": status(state), "review": assess(state), "artwork_parts": GUIDE_PARTS,
            "element_catalog": catalog, "shot_design": shots, "asset_plan": asset_plan(state, catalog, shots)}


@router.get("")
def index(request: Request):
    projects = studio.store.projects()
    with rack.lock:
        local = _local(request)
        model = rack.active.text if local and rack.active else None
        return dict(steps=STEPS, projects=projects, llm_enabled=_llm_enabled(), media=media_capabilities(), supports_shot_design=True,
                    can_configure=local, models_revision=rack.revision, video=video_catalog(rack.video_defaults()),
                    text_model=PROVIDERS[model.provider][0] + " · " + model.model if model else "")


@router.get("/models")
def models():
    return rack.status()


async def _secret_body(request: Request, schema):
    # FastAPI's default validation responses include the raw invalid input. Keep
    # both malformed JSON and validation errors out of the response and logs.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "需要 JSON 配置")
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or len(size) > 5 or int(size) > 32000:
        raise HTTPException(413, "配置内容过长")
    try:
        return schema.model_validate_json(await request.body())
    except ValidationError as exc:
        fields = {err["loc"] for err in exc.errors(include_input=False)}
        if ("preferences", "image_limit") in fields:
            raise HTTPException(422, f"每次真实生图上限应为 0 至 {MAX_IMAGES_PER_RUN} 的整数，0 表示关闭。") from None
        if ("preferences", "video_limit") in fields:
            raise HTTPException(422, f"每次真实视频上限应为 0 至 {MAX_SHOTS} 的整数，0 表示关闭。") from None
        if ("preferences", "video_budget_fen") in fields:
            raise HTTPException(422, "视频预算应为 0.01 至 1000000 元，或留空。") from None
        if ("preferences", "video_resolution") in fields or ("preferences",) in fields:
            raise HTTPException(422, "请检查视频模型和清晰度组合，Mini 和 Fast 仅支持 480p 和 720p。") from None
        raise HTTPException(422, "请检查模型 ID、密钥和配置格式。") from None


@router.post("/models")
async def save_models(request: Request):
    update = await _secret_body(request, Update)
    return await run_in_threadpool(studio.configure_models, update)


@router.post("/models/probe")
async def check_models(request: Request):
    probe = await _secret_body(request, Probe)
    return await run_in_threadpool(rack.probe, probe)


@router.post("/models/sample")
async def sample_text(request: Request):
    sample = await _secret_body(request, Sample)
    return await run_in_threadpool(rack.sample, sample)


@router.post("/project-design")
def project_design(request: DesignRequest):
    _guard(request.use_llm)
    calls = []
    with text_profile(request.use_llm), capture_calls(calls):
        design = design_parameters(request)
    return {**design, "calls": calls, "models_revision": rack.revision}


@router.post("/projects")
def create(payload: Project):
    if payload.settings.music_key or payload.settings.music_name:
        raise ValueError("请先创建项目，再导入背景音乐")
    return _view(studio.store.create(payload.title, payload.settings))


@router.get("/projects/{project}")
def read(project: str):
    return _view(studio.get(project))


@router.get("/projects/{project}/versions")
def versions(project: str):
    return studio.store.versions(project)


@router.get("/projects/{project}/subtitles.srt")
def download_subtitles(project: str):
    state = studio.get(project)
    if status(state)["subtitles"] != "success":
        raise ValueError("请先完成所有镜头的字幕对齐")
    cues = [row for row in state["outputs"]["subtitles"] if row["text"].strip()]
    if not cues:
        raise ValueError("当前没有可下载的字幕")
    content = subtitle_file(cues, state["settings"]["duration_seconds"])
    return Response(content, media_type="application/x-subrip; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="subtitles.srt"'})


@router.get("/projects/{project}/versions/{version}")
def snapshot(project: str, version: int):
    return _view(studio.store.get(project, version))


@router.get("/projects/{project}/trace/{revision}")
def debug_trace(project: str, revision: int):
    return trace(studio.store, project, revision)


@router.post("/projects/{project}/settings")
def update_settings(project: str, payload: ParameterChange):
    state = studio.writable(project, payload.revision)
    if all(v == state["settings"].get(k) for k, v in payload.settings.model_dump().items()
           if k not in {"video_config", "video_overrides"}):
        state["settings"] = payload.settings.model_dump()
        after_edit(state)
        if state["run"]:
            state["run"]["plan"]["settings"] = state["settings"]
        return _view(studio.store.save(state, "调整视频规格"))
    apply_settings(state, Plan(revision=payload.revision, settings=payload.settings, nodes=["brief"]))
    state["run"] = None
    return _view(studio.store.save(state, "修改项目参数"))


@router.post("/projects/{project}/restore/{version}")
def restore(project: str, version: int, payload: Revision):
    current = studio.writable(project, payload.revision)
    restored = studio.store.get(project, version)
    restored.update(revision=current["revision"], run=None)
    if restored.get("artwork", {}).get("status") == "running":
        restored.pop("artwork")
    return _view(studio.store.save(restored, f"恢复版本 {version}"))


@router.post("/projects/{project}/edit/{key}")
def change(project: str, key: str, payload: Edit):
    state = studio.writable(project, payload.revision)
    edit(state, key, payload.value)
    if key == "storyboard" and payload.frame_mode is not None:
        cfg = Settings.model_validate({**state["settings"], "frame_mode": payload.frame_mode,
                                      "frame_overrides": payload.frame_overrides or {}})
        apply_settings(state, Plan(revision=payload.revision, settings=cfg, nodes=["storyboard"]))
        if state.get("run") and state["run"]["status"] == "paused":
            state["run"]["plan"]["settings"] = cfg.model_dump()
    return _view(studio.store.save(state, "手动修改 " + BY_ID[key].label))


def _save_assets(state, affected, label):
    if affected:
        state["valid"]["asset_binding"] = sorted(set(state["valid"].get("asset_binding", [])) - set(affected))
        invalidate(state, "asset_binding", affected)
    after_edit(state)
    return _view(studio.store.save(state, label))


@router.post("/projects/{project}/assets")
def set_asset(project: str, request: AssetUpdate):
    state = studio.writable(project, request.revision)
    root = studio.store.path.parent
    previous = state["assets"].copy()
    old = next((card for card in previous if card["id"] == request.card.id), None)
    if old and request.guides is not None and not request.remove:
        # A change to the design brief alone must not invalidate shots or a paused run.
        existing = AssetDraft.model_validate({k: old[k] for k in AssetDraft.model_fields if k in old})
        if existing == request.card:
            save_guides(state, old["id"], request.guides, root)
            return _view(studio.store.save(state, f"保存生图参考 · {old['name']}"))
    update_cards(state, request.card, root, remove=request.remove)
    if request.remove:
        state.get("artwork_guides", {}).pop(request.card.id, None)
    elif request.guides is not None:
        save_guides(state, request.card.id or state["assets"][-1]["id"], request.guides, root)
    affected = changed_assignments(state, previous)
    label = "移除素材" if request.remove else "保存素材"
    return _save_assets(state, affected, f"{label} · {request.card.name}")


def _collect_missing(state, selection=None):
    """Materialize only missing elements from a valid revision. This has no model side effects."""
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    missing = {row["element_id"] for row in asset_plan(state, catalog, shot_design(state)) if row["status"] == "missing"}
    ids = set(selection) if selection is not None else missing
    if (selection is not None and len(ids) != len(selection)) or not ids.issubset(missing):
        raise ValueError("请只选择尚未收录的有效要素")
    for e in catalog:
        if e["id"] in ids:
            if len(e["name"]) > 70:
                raise ValueError("要素名称超过 70 字，请在素材库手动精简后保存")
            card = AssetDraft(kind=e["kind"], name=e["name"], aliases=e["aliases"],
                              description=e["description"][:1600], match_mode="auto")
            update_cards(state, card, studio.store.path.parent)
    return len(ids)


@router.post("/projects/{project}/assets/collect")
def collect_assets(project: str, request: CollectAssets):
    state = studio.writable(project, request.revision)
    count = _collect_missing(state, request.element_ids)
    return _save_assets(state, [], f"从剧本新建 {count} 张素材草稿")


@router.post("/projects/{project}/assets/match")
def match_assets(project: str, request: MatchAssets):
    state = studio.writable(project, request.revision)
    return suggest_links(request.action, state["assets"])


@router.get("/projects/{project}/assets")
def list_assets(project: str):
    state = studio.get(project)
    return {"revision": state["revision"], "cards": [c for c in state["assets"] if c["locked"]]}


@router.post("/projects/{project}/assets/copy")
def import_assets(project: str, request: CopyAssets):
    state = studio.writable(project, request.revision)
    source = studio.get(request.source)
    if source["revision"] != request.source_revision:
        raise Conflict("来源项目已更新，请重新选择要复制的素材")
    previous = state["assets"].copy()
    copy_cards(state, source, request.card_ids, studio.store.path.parent)
    return _save_assets(state, changed_assignments(state, previous), f"从其他项目复制 {len(request.card_ids)} 张素材卡")


@router.post("/projects/{project}/continuity")
def set_continuity(project: str, request: CrossShotReference):
    state = studio.writable(project, request.revision)
    affected = assign_reference(state, request, studio.store.path.parent)
    return _save_assets(state, affected, f"跨镜基准 · 第 {request.source_scene} 镜 · {len(request.subjects)} 项")


@router.post("/projects/{project}/asset-image/preview")
def preview_asset_image(project: str, request: ArtworkRequest):
    return artwork_preview(studio.writable(project, request.revision), request, studio.store.path.parent)


@router.post("/projects/{project}/asset-image/run")
def run_asset_image(project: str, request: ArtworkRequest, x_studio_confirm: str = Header(default="")):
    return _view(studio.start_artwork(project, request, x_studio_confirm))


@router.post("/projects/{project}/asset-video/preview")
def preview_asset_video(project: str, request: ClipRequest):
    return clip_preview(studio.writable(project, request.revision), request, studio.store.path.parent)


@router.post("/projects/{project}/asset-video/run")
def run_asset_video(project: str, request: ClipRequest, x_studio_confirm: str = Header(default="")):
    return _view(studio.start_artwork(project, request, x_studio_confirm))


@router.post("/projects/{project}/images")
async def upload_reference(project: str, request: Request):
    studio.get(project)
    length = request.headers.get("content-length", "")
    if not length.isdigit() or len(length) > 10 or int(length) > MAX_IMAGE_SIZE + 8192:
        raise HTTPException(413, "单张图片最大 12 MiB")
    async with request.form(max_files=1, max_fields=0) as form:
        upload = form.get("file")
        if not hasattr(upload, "read"):
            raise ValueError("请选择一张基准图")
        data = await upload.read(MAX_IMAGE_SIZE + 1)
    return save_image(studio.store.path.parent, project, data)


@router.get("/projects/{project}/images/{key}")
def image_reference(project: str, key: str):
    path = reference_path(studio.store.path.parent, project, key)
    if not path.is_file():
        raise HTTPException(404, "找不到图片")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


@router.post("/projects/{project}/lock")
def lock(project: str, request: Lock):
    state = studio.writable(project, request.revision)
    ids = set(state["locks"].get(request.node, []))
    if request.locked:
        if request.scene_index not in state["valid"].get(request.node, []):
            raise ValueError("只能锁定已完成的镜头")
        ids.add(request.scene_index)
    else:
        ids.discard(request.scene_index)
    state["locks"][request.node] = sorted(ids)
    action = "锁定" if request.locked else "解锁"
    return _view(studio.store.save(state, f"{action}第 {request.scene_index} 镜 · {BY_ID[request.node].label}"))


@router.post("/projects/{project}/frames")
def set_frames(project: str, request: ImportFrames):
    state = studio.writable(project, request.revision)
    i = request.scene_index
    if i not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成分镜")
    urls = []
    for key in [request.first, request.last] if request.last else [request.first]:
        if not reference_path(studio.store.path.parent, project, key).is_file():
            raise ValueError("请先上传本项目的参考图")
        urls.append("studio-reference://" + key)
    row = dict(scene_index=i, description=state["outputs"]["storyboard"][i-1]["description"],
               source="local", first_frame_url=urls[0], last_frame_url=urls[1] if request.last else None,
               reference_urls=urls)
    merge_output(state, "generate_ref_images", [row], [i])
    after_edit(state, "generate_ref_images", i)
    return _view(studio.store.save(state, f"导入第 {i} 镜参考图"))


@router.post("/projects/{project}/frames/review")
def review_frames(project: str, request: ReviewFrames):
    """Re-approve only the reviewed local files. Their original provenance stays intact."""
    state = studio.writable(project, request.revision)
    ids = sorted(set(request.scene_indexes))
    if len(ids) != len(request.scene_indexes):
        raise ValueError("请勿重复选择镜头")
    old = {row["scene_index"]: row for row in state["outputs"].get("generate_ref_images", [])}
    settings = state["settings"]
    for i in ids:
        if i not in state["valid"].get("storyboard", []) or i not in old:
            raise ValueError(f"第 {i} 镜缺少有效分镜或旧图")
        if i in state["valid"].get("generate_ref_images", []) or i in state.get("retained_first", []):
            raise ValueError(f"第 {i} 镜已有可用参考帧，无需重新采用")
        mode = settings["frame_overrides"].get(i, settings["frame_mode"])
        urls = [old[i].get("first_frame_url")]
        if old[i].get("last_frame_url") or mode == "first_last_frame":
            urls.append(old[i].get("last_frame_url"))
        for url in urls:
            if not url or not url.startswith("studio-reference://") or not reference_path(
                studio.store.path.parent, project, url.removeprefix("studio-reference://")
            ).is_file():
                raise ValueError(f"第 {i} 镜缺少实际参考图，请在镜头素材中补齐或重新制作")
    merge_output(state, "generate_ref_images", [old[i] for i in ids], ids)
    for i in ids:
        after_edit(state, "generate_ref_images", i)
    label = "复核沿用第 " + "、".join(map(str, ids)) + " 镜参考图"
    return _view(studio.store.save(state, label))


@router.post("/projects/{project}/video-version")
def adopt_video(project: str, request: AdoptVideo):
    state = studio.writable(project, request.revision)
    i = request.scene_index
    protected(state, "video_generation", [i])
    if i not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成该镜分镜")
    row = next((v for v in state.get("video_versions", [])
                if v["scene_index"] == i and v["version_id"] == request.version_id), None)
    if not row:
        raise ValueError("找不到该镜头的视频版本，请刷新后再试")
    if row["duration"] != state["outputs"]["storyboard"][i - 1]["duration"]:
        raise ValueError("此版本时长和当前分镜不同，请先核对分镜时长")
    url = row["video_url"]
    if not url.startswith("mock://") and not media_path(
        studio.store.path.parent, project, url.removeprefix("studio-clip://")
    ).is_file():
        raise ValueError("该视频文件已缺失，请重新导入")
    merge_output(state, "video_generation", [row], [i])
    after_edit(state, "video_generation", i)
    return _view(studio.store.save(state, f"采用第 {i} 镜视频 V{row['version_number']}"))


@router.post("/projects/{project}/music")
async def upload_music(project: str, request: Request, revision: int = Query(ge=0)):
    state = studio.writable(project, revision)
    if state["settings"]["audio_mode"] != "music":
        raise ValueError("请先在项目参数中选择「仅背景音乐」")
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or len(size) > 10 or int(size) > MAX_MUSIC_SIZE + 8192:
        raise HTTPException(413, "单首背景音乐最大 32 MiB")
    async with request.form(max_files=1, max_fields=0) as form:
        upload = form.get("file")
        if not getattr(upload, "filename", ""):
            raise ValueError("请选择音频文件")
        name = Path(upload.filename.replace("\\", "/"))
        track = await run_in_threadpool(save_music, studio.store.path.parent, project,
                                        await upload.read(MAX_MUSIC_SIZE + 1), name.suffix)
    state["settings"].update(music_key=track["key"], music_name=name.name[:140])
    invalidate(state, "timeline", [0])
    after_edit(state)
    if state.get("run"):
        state["run"]["plan"]["settings"] = state["settings"]
    return _view(studio.store.save(state, "导入背景音乐"))


@router.get("/projects/{project}/music/{key}")
def listen_music(project: str, key: str):
    path = music_path(studio.store.path.parent, project, key)
    if not path.is_file():
        raise HTTPException(404, "背景音乐文件不存在")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"})


@router.post("/projects/{project}/footage/{index}")
async def upload_clip(project: str, index: int, request: Request, revision: int, offset: float = Query(0, ge=0, le=1800)):
    state = studio.writable(project, revision)
    if index not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成分镜")
    protected(state, "video_generation", [index])
    size = request.headers.get("content-length", "")
    if not size.isdigit() or len(size) > 10 or int(size) > MAX_CLIP_SIZE + 8192:
        raise HTTPException(413, "单段视频最多 256 MiB")
    shot = state["outputs"]["storyboard"][index-1]
    async with request.form(max_files=1, max_fields=0) as form:
        upload = form.get("file")
        if not getattr(upload, "filename", ""):
            raise ValueError("请上传一段视频")
        try:
            row = await run_in_threadpool(import_clip, studio.store.path.parent, project, upload.file,
                                         upload.filename, shot["duration"], offset)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
    merge_output(state, "video_generation", [dict(scene_index=index, **row)], [index])
    after_edit(state, "video_generation", index)
    return _view(studio.store.save(state, f"导入第 {index} 镜视频"))


@router.get("/projects/{project}/media/{filename}")
def download_media(project: str, filename: str):
    path = media_path(studio.store.path.parent, project, filename)
    if not path.is_file():
        raise HTTPException(404, "素材不存在")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


@router.post("/projects/{project}/playback/{filename}")
def playback(project: str, filename: str):
    try:
        return {"key": playback_copy(studio.store.path.parent, studio.get(project), filename)}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/projects/{project}/chat")
def chat(project: str, request: Message, http_request: Request):
    _guard(request.use_llm)
    state = studio.writable(project, request.revision)
    memory_reply = memory_command(request.message, state["memory"])
    if memory_reply is not None:
        state["history"] += [{"role": "user", "content": request.message, "memory": True},
                             {"role": "assistant", "content": memory_reply, "memory": True}]
        return {"project": _view(studio.store.save(state, "项目记忆"))}
    command = library_command(request.message, state["assets"])
    if command:
        if command.get("collect"):
            count = _collect_missing(state)
            reply = (f"已收录 {count} 项素材草稿。请在素材库核对角色三视图和场景全景，锁定后再用于制作。"
                     if count else "剧本清单里没有待收录的素材。" if state["valid"].get("key_elements")
                     else "请先完成要素提取，再收录缺失素材。")
        elif "notice" in command:
            reply = command.pop("notice")
        else:
            links = command["canvas"]
            if links["output"] == "clip":
                defaults = video_planning.project_defaults({**state["settings"], "_video_defaults": rack.video_defaults()})
                links["video_choice"] = video_planning.choice(request.message, defaults)
                links["video_budget_fen"] = video_planning.budget_in(request.message)
            matches = [c["name"] for c in state["assets"] if c["id"] in links["card_ids"]]
            reply = ("已找到" + "、".join(matches) + "。请在素材画布核对连线。" if matches else "")
            reply += "。".join(links["notes"])
        state["history"] += [{"role": "user", "content": request.message},
                             {"role": "assistant", "content": reply.rstrip("。") + "。本次未调用模型。"}]
        if "design" in command:
            # Validate the input files before recording a successful chat action.
            draft = ArtworkRequest(revision=state["revision"] + 1, **command["design"])
            command["design"] = {**draft.model_dump(), **artwork_preview(state, draft, studio.store.path.parent)}
        current = studio.store.save(state, "导演整理素材")
        return {"project": _view(current), **command}
    if (request.message.strip().rstrip("。！!") in ("继续", "继续执行", "继续剩余步骤") and state["run"]
            and state["run"]["status"] in ("paused", "failed") and state["run"]["pending"]):
        return resume_preview(project, Revision(revision=request.revision))
    completed = [key for key, value in status(state).items() if value == "success"]
    review = assess(state)
    context = dict(**state["settings"], history=[m for m in state["history"] if not m.get("memory")],
                   memory=state["memory"], completed=completed, valid=state["valid"],
                   image_limit=media_capabilities()["images"], video_limit=media_capabilities()["videos"],
                   _video_defaults=rack.video_defaults(), can_configure=_local(http_request),
                   selected_nodes=request.selected_nodes, selected_shots=request.selected_shots,
                   outputs=state["outputs"], review=review, logs=state["logs"], local_clips=review["local_clips"],
                   storyboard=state["outputs"].get("storyboard", []) if "storyboard" in completed else [])
    context["assets"] = [{k: card.get(k, "") for k in ("name", "aliases", "kind", "look", "description", "variations", "scene_indexes", "match_mode")}
                         for card in state["assets"] if card["locked"]]
    context["_cards"] = state["assets"]
    context["asset_plan"] = asset_plan(state, element_catalog(state["outputs"].get("key_elements", [])), shot_design(state))
    calls = []
    with text_profile(request.use_llm), capture_calls(calls):
        answer = plan_message(request.message, context, use_llm=request.use_llm)
    if context.get("inspected"):
        names = {"recent_runs": "执行记录", "review": "项目复核", "asset_library": "素材库",
                 **{k: s.label for k, s in BY_ID.items()}}
        answer["reply"] = "已查阅" + "、".join(names[k] for k in context["inspected"]) + "。" + answer["reply"]
    settings = Settings.model_validate({**state["settings"], **{
        k: answer[k] for k in state["settings"] if k in answer
    }})
    for field in ("duration_seconds", "scene_count", "ratio", "style", "audience", "audio_mode"):
        if state["settings"][field] != getattr(settings, field):
            settings.design_sources[field] = "text"
    configure_frames = answer.get("configure_frames", False)
    plan = Plan(revision=request.revision, message=request.message,
                use_llm=request.use_llm and not configure_frames and not answer.get("local_video_plan"),
                configure_frames=configure_frames, tail_only=answer.get("tail_only", False),
                settings=settings, nodes=answer["nodes"],
                scene_indexes=answer["scene_indexes"], reply=answer["reply"], instruction=answer["instruction"],
                changes=answer.get("changes", []), reuse_valid=answer.get("reuse_valid", False),
                video_choice=answer.get("video_choice"), video_choices=answer.get("video_choices", {}),
                video_budget_fen=answer.get("video_budget_fen"), keep_existing_video=answer.get("keep_existing_video", False),
                export_resolution=answer.get("export_resolution", "auto"),
                export_mode=answer.get("export_mode", "mock"),
                local_speech=answer.get("local_speech", False) and "voiceover" in answer["nodes"])
    if not plan.nodes and not plan.changes and not plan.configure_frames:
        state["history"] += [{"role": "user", "content": request.message},
                             {"role": "assistant", "content": plan.reply, "calls": calls}]
        return {"project": _view(studio.store.save(state, "导演对话"))}
    return {**preview(state, plan), "planning_calls": calls}


@router.post("/projects/{project}/preview")
def estimate(project: str, plan: Plan):
    _guard(plan.use_llm)
    return preview(studio.get(project), plan)


@router.post("/projects/{project}/run")
def run(project: str, plan: Plan, x_studio_confirm: str = Header(default="")):
    _guard(plan.use_llm)
    return _view(studio.start(project, plan, x_studio_confirm))


@router.post("/projects/{project}/pause")
def pause(project: str):
    return studio.cancel(project)


def _resume_plan(project: str, payload: Revision):
    state = studio.writable(project, payload.revision)
    run = state["run"]
    if not run or not run["pending"] or run["status"] not in ("paused", "failed"):
        raise ValueError("当前没有可继续的任务")
    plan = Plan.model_validate({**run["plan"], "revision": payload.revision, "nodes": run["pending"],
                                "resume_id": run["id"],
                                "pause_after": "", "message": "", "reply": "", "changes": [],
                                "real_images": run["plan"].get("real_images", False) and "generate_ref_images" in run["pending"],
                                "real_video": run["plan"].get("real_video", False) and "video_generation" in run["pending"],
                                "local_speech": run["plan"].get("local_speech", False) and "voiceover" in run["pending"],
                                "export_mode": run["plan"].get("export_mode", "mock") if "video_integration" in run["pending"] else "mock"})
    _guard(plan.use_llm)
    return state, plan


@router.post("/projects/{project}/resume-preview")
def resume_preview(project: str, payload: Revision):
    state, plan = _resume_plan(project, payload)
    return preview(state, plan)


@router.post("/projects/{project}/resume")
def resume(project: str, payload: Revision):
    _, plan = _resume_plan(project, payload)
    return _view(studio.start(project, plan))
