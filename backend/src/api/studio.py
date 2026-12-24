"""HTTP API for the conversational director and the workflow editor."""
import hmac
import os
import re
from contextlib import nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError

from agents.director import (
    file_check_command, library_command, needs_frame_review, plan_message, resume_command, resume_shots,
    resume_steps, resume_through, retry_command, round_request, task_constraints,
)
from agents.edit_planning import propose_edit, rehearsal, relink
from agents import assembly, clip_planning, finishing, footage_review, rough_cut, video_planning
from agents.project_design import DesignRequest, design_parameters
from agents.project_review import assess, media_observation, memory_conflicts, task_observation, update_memory
from agents.revisions import feedback_edits
from graphs.studio import BY_ID, STEPS, DirectorGoal, GoalLimits, Plan, Settings
from harness import auto_delivery, experiments, goals
from harness.continuation import resume_plan
from harness.clip_edits import apply_adoption, apply_assembly
from harness.studio import Harness, after_edit, apply_settings, edit, invalidate, merge_output, protected, status, trace
from services.project_media import (
    MAX_CLIP_SIZE, MAX_MUSIC_SIZE, checked_music, import_clip, import_recording, media_path, music_path, playback_copy,
    recorded_media_available, save_music, voice_capacities,
)
from services.continuity import CrossShotReference, assign_reference
from services.asset_matching import asset_plan, suggest_links
from services.shot_design import MAX_IMAGES_PER_RUN, MAX_SHOTS, FrameMode, Strategy, changed_assignments, element_catalog, shot_design
from services.llm_types import LLMProviderError, LLMStructuredParseError
from services.local_edit import subtitle_file
from services.studio_artwork import GUIDE_PARTS, ArtworkRequest, DesignGuide, artwork_preview, save_guides
from services.asset_video import ClipRequest, clip_preview
from services.video_cost import video_catalog
from services.studio_assets import (
    AssetDraft, CardID, MAX_IMAGE_SIZE, copy_cards, read_reference, reference_path, save_image, update_cards,
)
from services.studio_generation import media_capabilities
from services.studio_models import PROVIDERS, Probe, Sample, Update, rack, text_profile
from services.studio_usage import capture_calls
from services.studio_vault import VaultError
from services.studio_store import Conflict, StudioStore
from services.studio_runtime import Charge
from services import studio_bundle, studio_delivery, studio_files
from services.studio_review import Decision, checksum, decide, previous_audition, verify_clip_hash
from services.studio_edit import EditDecision, film_shots, follow_versions, save_edit
from services.studio_choices import (
    ClipSelection, SavedSelection, clip_id, import_candidates, prepare_adoption, propose_clip, resolve_selection, save_selection,
)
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
                        {"chat", "run", "resume", "resume-preview", "retry-preview", "delivery-preview",
                         "preview", "trial-plan", "project-design", "reconcile"})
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
    autonomous: bool | None = None
    goal_limits: GoalLimits = Field(default_factory=GoalLimits)
    selected_nodes: list[str] = Field(default_factory=list, max_length=len(STEPS))
    selected_shots: list[int] = Field(default_factory=list, max_length=60)


class Edit(BaseModel):
    revision: int
    value: Any
    frame_mode: Strategy | None = None
    frame_overrides: dict[int, FrameMode] | None = None


class Revision(BaseModel):
    revision: int


class RoundTrial(Revision):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class ResumePreview(Revision):
    model_config = ConfigDict(extra="forbid")
    through: str = Field(default="", max_length=40)
    scene_indexes: list[StrictInt] | None = Field(default=None, min_length=1, max_length=MAX_SHOTS)
    nodes: list[str] | None = Field(default=None, min_length=1, max_length=len(STEPS))


class RetryPreview(Revision):
    source: StrictInt = Field(ge=1)
    line: str | None = Field(default=None, max_length=3000)


class DeliveryPreview(Revision):
    delivery: finishing.Delivery


class Lock(Revision):
    node: Literal["generate_ref_images", "video_generation", "voiceover"]
    scene_index: int = Field(ge=1, le=60)
    locked: bool


class AdoptTake(Revision):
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
    review = assess(state, studio.store.path.parent)
    review["pending_receipts"] = studio.runtime.pending_scenes(state["id"])
    return {**state, "status": status(state), "review": review, "retry_targets": goals.retry_targets(state),
            "auto_delivery": auto_delivery.offer(state),
            "artwork_parts": GUIDE_PARTS,
            "asset_clips": [dict(c, clip_id=clip_id(c)) for c in state.get("asset_clips", [])],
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


def _check_package_size(request: Request):
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or len(size) > 10 or int(size) > studio_bundle.MAX_BYTES + 1024 * 1024:
        raise HTTPException(413, "工程文件或工程包不能超过 2 GiB")


@router.post("/projects/import")
async def import_snapshot(request: Request):
    _check_package_size(request)
    async with request.form(max_files=1, max_fields=0) as form:
        upload = form.get("file")
        if not getattr(upload, "filename", "").lower().endswith(".zip"):
            raise ValueError("请选择工作台导出的 ZIP 工程包")
        state = await run_in_threadpool(studio_bundle.restore, studio.store, upload.file, _view)
    return _view(state)


@router.post("/projects/{project}/files/check")
def check_files(project: str, request: Revision):
    state = studio.writable(project, request.revision)
    return studio_files.audit(studio.store.path.parent, state, canvas=studio.store.canvas.archive(project))


@router.post("/projects/{project}/delivery-check")
def check_delivery(project: str, request: Revision):
    return studio_delivery.check(studio.store.path.parent, studio.writable(project, request.revision))


@router.post("/projects/{project}/auto-delivery")
def set_auto_delivery(project: str, request: auto_delivery.Permission):
    return _view(auto_delivery.configure(studio, project, request))


@router.post("/projects/{project}/files/restore")
async def restore_files(project: str, request: Request):
    _check_package_size(request)
    async with request.form(max_files=1, max_fields=1) as form:
        upload = form.get("file")
        if not getattr(upload, "filename", ""):
            raise ValueError("请选择原文件或工作台导出的 ZIP 工程包")
        selection = studio_files.RestoreSelection.model_validate_json(form.get("selection", ""))
        state = await run_in_threadpool(studio_files.restore_files, studio, project, selection,
                                        upload.file, upload.filename.lower().endswith(".zip"))
    return _view(state)


def _zip_response(build):
    with NamedTemporaryFile(prefix="studio-", suffix=".zip", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        return FileResponse(path, filename=build(path), media_type="application/zip",
                            headers={"Cache-Control": "no-store"}, background=BackgroundTask(path.unlink, missing_ok=True))
    except Exception:
        path.unlink(missing_ok=True)
        raise


@router.get("/projects/{project}/bundle")
def download_bundle(project: str, revision: int = Query(ge=0),
                    canvas_revision: int | None = Query(default=None, ge=0),
                    layout_revision: int | None = Query(default=None, ge=0)):
    state = studio.store.get(project, revision)
    if canvas_revision is None and layout_revision is None:
        # Old Studio links can name historical revisions, which have no associated canvas.
        canvas = studio.store.canvas.archive(project) if studio.store.get(project)["revision"] == revision else None
    elif canvas_revision is None or layout_revision is None:
        raise ValueError("导出自由画布需要同时提供画布内容和布局版本")
    else:
        # A canvas export must never silently fall back to a Studio-only snapshot.
        canvas = studio.store.canvas.archive(project, expected=(revision, canvas_revision, layout_revision),
                                             title=state["title"])

    def build(path):
        studio_bundle.pack(studio.store.path.parent, state, path, canvas=canvas)
        return f"studio-{project[:8]}-v{revision}.zip"
    return _zip_response(build)


@router.get("/projects/{project}/delivery-package")
def download_delivery(project: str, revision: int = Query(ge=0), receipt: str = Query(pattern="^[a-f0-9]{64}$")):
    state = studio.writable(project, revision)

    def build(path):
        label = studio_delivery.pack(studio.store.path.parent, state, path, receipt)
        if studio.store.get(project)["revision"] != revision:
            raise Conflict("打包期间项目有更新，请重新核对交付版本")
        return f"delivery-{label}-v{revision}.zip"
    return _zip_response(build)


@router.get("/projects/{project}")
def read(project: str):
    return _view(studio.get(project))


@router.get("/projects/{project}/versions")
def versions(project: str):
    return studio.store.versions(project)


@router.get("/projects/{project}/usage")
def usage(project: str):
    from harness.recovery import partial_first
    state = studio.get(project)
    run = state.get("run") or {}
    task = state.get("director_task") or {}
    report = studio.runtime.report(project, goal=run.get("goal_id", task.get("id")),
                                   ceilings=run.get("ceilings", task.get("limits")))
    for row in report["operations"]:
        if (row["job"] == run.get("id") and row["kind"] == "image" and row["status"] == "unknown"
                and row["saved"] == 1 and (key := partial_first(state, studio.runtime.find(project, row["id"])))):
            row["partial_first"] = key
    return report


class Reconcile(Revision):
    action: Literal["recover", "charged", "released"]
    keep_first: StrictBool = False
    note: str = Field(default="", max_length=160)
    actual_fen: StrictInt | None = Field(default=None, ge=0, le=100_000_000)


@router.post("/projects/{project}/operations/{operation}/reconcile")
def reconcile(project: str, operation: str, request: Reconcile):
    from harness.recovery import reconcile_operation
    return _view(reconcile_operation(studio, project, operation, request))


@router.get("/projects/{project}/subtitles.srt")
def download_subtitles(project: str):
    state = studio.get(project)
    if not state.get("edit_decision") and status(state)["subtitles"] != "success":
        raise ValueError("请先完成所有镜头的字幕对齐")
    track = state["outputs"].get("subtitles", [])
    duration = state["settings"]["duration_seconds"]
    if state.get("edit_decision"):
        if not state["valid"].get("timeline"):
            raise ValueError("请先更新剪辑时间线，再下载剪辑后字幕")
        track = state["outputs"]["timeline"]
        duration = track[-1]["end"]
    cues = [row for row in track if row["text"].strip()]
    if not cues:
        raise ValueError("当前没有可下载的字幕")
    content = subtitle_file(cues, duration)
    return Response(content, media_type="application/x-subrip; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="subtitles.srt"'})


@router.get("/projects/{project}/versions/{version}")
def snapshot(project: str, version: int):
    return _view(studio.store.get(project, version))


@router.get("/projects/{project}/trace/{revision}")
def debug_trace(project: str, revision: int):
    return trace(studio.store, project, revision)


@router.post("/projects/{project}/trace/{source}/trial")
def run_trial(project: str, source: int, request: Revision):
    return experiments.trial(studio, project, source, studio.writable(project, request.revision))


@router.post("/projects/{project}/trial-plan")
def run_plan_trial(project: str, plan: Plan, fill_inputs: bool = False):
    return experiments.trial_plan(studio, studio.writable(project, plan.revision), plan, fill_inputs=fill_inputs)


@router.post("/projects/{project}/rounds/{number}/trial")
def run_round_trial(project: str, number: int, request: RoundTrial):
    return experiments.round_trial(studio, studio.writable(project, request.revision), number, request.task_id)


@router.post("/projects/{project}/trials/{identifier}/adopt")
def adopt_trial(project: str, identifier: str, request: Revision):
    return _view(experiments.adopt_trial(studio, studio.writable(project, request.revision), identifier))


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
    if task := state.get("director_task"):
        task.update(status="stale", detail="项目参数已调整，请按当前版本重新规划", checks=[])
    return _view(studio.store.save(state, "修改项目参数"))


@router.post("/projects/{project}/restore/{version}")
def restore(project: str, version: int, payload: Revision):
    current = studio.writable(project, payload.revision)
    restored = studio.store.get(project, version)
    restored.update(revision=current["revision"], run=None)
    restored.pop("director_task", None)
    if restored.get("artwork", {}).get("status") == "running":
        restored.pop("artwork")
    return _view(studio.store.save(restored, f"恢复版本 {version}"))


@router.post("/projects/{project}/edit/{key}")
def change(project: str, key: str, payload: Edit):
    state = studio.writable(project, payload.revision)
    cfg = None
    if key == "storyboard" and payload.frame_mode is not None:
        cfg = Settings.model_validate({**state["settings"], "frame_mode": payload.frame_mode,
                                      "frame_overrides": payload.frame_overrides or {}})
    edit(state, key, payload.value, frame_settings=cfg)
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
    state = studio.writable(project, request.revision)
    return _asset_estimate(state, artwork_preview(state, request, studio.store.path.parent))


def _asset_estimate(state, result):
    charge = (Charge("asset_image", 0, "image", 1, {}) if result["images"] else
              Charge("asset_video", 0, "video", 1, {}, result["estimate"]["estimated_fen"]))
    goal, limits = goals.asset_budget(state)
    report = studio.runtime.report(state["id"], [charge], goal, limits)
    if goal:
        result["task_budget"] = report["budgets"]["goal"]
    step = "generate_ref_images" if result["images"] else "video_generation"
    errors = [*report["errors"], *memory_conflicts(state, {step: [0]})]
    if errors:
        result.setdefault("errors", []).extend(errors)
        result["confirmation"] = ""
    return result


@router.post("/projects/{project}/asset-image/run")
def run_asset_image(project: str, request: ArtworkRequest, x_studio_confirm: str = Header(default="")):
    return _view(studio.start_artwork(project, request, x_studio_confirm))


@router.post("/projects/{project}/asset-video/preview")
def preview_asset_video(project: str, request: ClipRequest):
    state = studio.writable(project, request.revision)
    return _asset_estimate(state, clip_preview(state, request, studio.store.path.parent))


@router.post("/projects/{project}/asset-video/run")
def run_asset_video(project: str, request: ClipRequest, x_studio_confirm: str = Header(default="")):
    return _view(studio.start_artwork(project, request, x_studio_confirm))


@router.post("/projects/{project}/asset-clips/import")
async def import_asset_clips(project: str, request: Request, revision: int = Query(ge=0),
                             card_ids: list[CardID] | None = Query(None, max_length=16)):
    state = studio.writable(project, revision)
    size = request.headers.get("content-length", "")
    if not size.isdigit() or len(size) > 10 or int(size) > studio_bundle.MAX_BYTES + MAX_SHOTS * 8192:
        raise HTTPException(413, "每批候选短片合计最多 2 GiB")
    async with request.form(max_files=MAX_SHOTS, max_fields=0) as form:
        uploads = form.getlist("files")
        if not uploads or len(uploads) != len(form.multi_items()) or any(not getattr(f, "filename", "") for f in uploads):
            raise ValueError("请通过 files 选择本地候选短片")
        if any(f.size > MAX_CLIP_SIZE for f in uploads) or sum(f.size for f in uploads) > studio_bundle.MAX_BYTES:
            raise HTTPException(413, "单段视频最多 256 MiB，每批合计最多 2 GiB")
        try:
            auto_delivery.retain(state)
            saved = await run_in_threadpool(import_candidates, studio.store, state, uploads, card_ids or [])
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, "无法保存候选短片，请核对存储空间与写入权限。本批未导入") from exc
    return _view(saved)


@router.post("/projects/{project}/asset-clips/assemble/preview")
def preview_assembly(project: str, request: assembly.Assembly):
    return assembly.propose(studio.store.path.parent, studio.writable(project, request.revision), request)


@router.post("/projects/{project}/asset-clips/assemble")
def assemble_clips(project: str, request: assembly.Assembly, x_studio_confirm: str = Header(default="")):
    state = studio.writable(project, request.revision)
    draft = assembly.propose(studio.store.path.parent, state, request)
    if draft["receipt"] != x_studio_confirm:
        raise Conflict("请重新核对候选短片、文案和剪辑范围")
    label = apply_assembly(state, draft)
    return _view(studio.store.save(state, label))


@router.post("/projects/{project}/asset-clips/adopt/preview")
def adoption_preview(project: str, request: ClipSelection):
    state = studio.writable(project, request.revision)
    return prepare_adoption(studio.store.path.parent, state, request)[1]


@router.post("/projects/{project}/asset-clips/match")
def match_clips(project: str, request: clip_planning.MatchRequest):
    state = studio.writable(project, request.revision)
    return clip_planning.recommend(studio.store.path.parent, state, request)


@router.post("/projects/{project}/asset-clips/adopt-batch")
def adopt_batch(project: str, request: clip_planning.BatchAdoption, manual: bool = False):
    state = studio.writable(project, request.revision)
    rows, changes = clip_planning.verify_batch(studio.store.path.parent, state, request)
    ids = [row["scene_index"] for row in rows]
    merge_output(state, "video_generation", rows, ids)
    follow_versions(state, rows, changes)
    for i in ids:
        after_edit(state, "video_generation", i)
    label = "采用候选短片 · 第 " + "、".join(map(str, ids)) + " 镜"
    return _view(auto_delivery.save_input(studio, state, label, shots=ids, manual=manual))


@router.post("/projects/{project}/asset-clips/adopt")
def adopt_clip(project: str, request: ClipSelection, x_studio_confirm: str = Header(default=""),
               sync_edit: bool = False, manual: bool = False):
    state = studio.writable(project, request.revision)
    row, proposal = prepare_adoption(studio.store.path.parent, state, request)
    receipt = proposal.get("sync_receipt") if sync_edit else proposal["receipt"]
    if not receipt or receipt != x_studio_confirm:
        raise Conflict("请重新预览候选短片和裁切范围")
    label = apply_adoption(state, row, proposal, sync_edit)
    return _view(auto_delivery.save_input(studio, state, label, shots=[request.scene_index], manual=manual))


@router.post("/projects/{project}/selections")
def store_selection(project: str, request: SavedSelection):
    state = studio.writable(project, request.revision)
    save_selection(studio.store.path.parent, state, request)
    return _view(studio.store.save(state, "保存选材 · " + request.name))


@router.get("/projects/{project}/selections/{identifier}")
def read_selection(project: str, identifier: str):
    return resolve_selection(studio.store.path.parent, studio.get(project), identifier)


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
    root = studio.store.path.parent
    path = reference_path(root, project, key)
    if not path.is_file():
        raise HTTPException(404, "找不到图片")
    try:
        data = read_reference(root, project, key)
    except ValueError as exc:
        raise Conflict("参考图与保存的版本不符，请检查工程文件") from exc
    return Response(data, media_type="image/" + ("jpeg" if path.suffix == ".jpg" else path.suffix[1:]),
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


@router.post("/projects/{project}/lock")
def lock(project: str, request: Lock):
    state = studio.writable(project, request.revision)
    ids = set(state["locks"].get(request.node, []))
    if request.locked:
        if request.scene_index not in state["valid"].get(request.node, []):
            raise ValueError("只能锁定已完成的镜头")
        if request.node == "voiceover":
            take = next(v for v in state["outputs"]["voiceover"] if v["scene_index"] == request.scene_index)
            if not take["audio_url"].startswith("studio-speech://"):
                raise ValueError("请先制作或导入本镜试听，再锁定旁白")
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
        read_reference(studio.store.path.parent, project, key)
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
            if not url or not url.startswith("studio-reference://"):
                raise ValueError(f"第 {i} 镜缺少实际参考图，请在镜头素材中补齐或重新制作")
            read_reference(studio.store.path.parent, project, url.removeprefix("studio-reference://"))
    merge_output(state, "generate_ref_images", [old[i] for i in ids], ids)
    for i in ids:
        after_edit(state, "generate_ref_images", i)
    label = "复核沿用第 " + "、".join(map(str, ids)) + " 镜参考图"
    return _view(studio.store.save(state, label))


@router.post("/projects/{project}/video-version")
def adopt_video(project: str, request: AdoptTake):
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
    if not url.startswith("mock://"):
        digest = checksum(media_path(studio.store.path.parent, project, url.removeprefix("studio-clip://")))
        verify_clip_hash(row, digest)
        row = {**row, "sha256": digest}
    merge_output(state, "video_generation", [row], [i])
    after_edit(state, "video_generation", i)
    return _view(auto_delivery.save_input(studio, state, f"采用第 {i} 镜视频 V{row['version_number']}", shots=[i]))


@router.post("/projects/{project}/voice-version")
def adopt_voice(project: str, request: AdoptTake):
    state = studio.writable(project, request.revision)
    i = request.scene_index
    protected(state, "voiceover", [i])
    row = previous_audition(studio.store.path.parent, state, i, request.version_id)
    merge_output(state, "voiceover", [row], [i])
    if row.get("review"):
        state.setdefault("voice_approvals", {})[str(i)] = row["review"]
    else:
        state.get("voice_approvals", {}).pop(str(i), None)
    after_edit(state, "voiceover", i)
    return _view(auto_delivery.save_input(studio, state, f"采用第 {i} 镜旁白 V{row['version_number']}", shots=[i]))


@router.post("/projects/{project}/review")
def review_media(project: str, request: Decision):
    state = studio.writable(project, request.revision)
    try:
        decide(studio.store.path.parent, state, request)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    key, i = request.target, request.scene_index
    reviewed_delivery = False
    if key == "video_generation":
        invalidate(state, key, [i])
    elif key == "voiceover":
        state["valid"]["timeline"] = []
        invalidate(state, "timeline", [0])
    elif key == "video_integration":
        reviewed_delivery = goals.review_delivery(state, request.verdict, request.note)
        archive = state["outputs"].get("asset_management")
        if archive and state["valid"].get("asset_management"):
            archive["delivery"] = state["outputs"][key]
            archive.setdefault("acceptance", {})["status"] = (
                "unchecked" if request.verdict == "clear" else request.verdict)
    if not reviewed_delivery and (key != "video_integration" or (state.get("run") or {}).get("status") != "success"):
        after_edit(state)
    label = "人工验收 · " + BY_ID[key].label + (f" · 第 {i} 镜" if i else "")
    if key in {"video_generation", "voiceover"} and request.verdict == "approved":
        return _view(auto_delivery.save_input(studio, state, label, shots=[i]))
    return _view(studio.store.save(state, label))


@router.post("/projects/{project}/rough-cut")
def rough_cut_preview(project: str, request: rough_cut.RoughCut):
    state = studio.writable(project, request.revision)
    return rough_cut.propose(state, studio.store.path.parent, request)


@router.post("/projects/{project}/edit-decision/relink")
def preview_relink(project: str, request: Revision):
    return relink(studio.writable(project, request.revision), studio.store.path.parent)


@router.post("/projects/{project}/edit-decision/fit-voice")
def preview_voice_fit(project: str, request: rough_cut.VoiceFit):
    state = studio.writable(project, request.revision)
    return rough_cut.fit_voice(state, studio.store.path.parent, request)


@router.post("/projects/{project}/edit-decision/separate")
def preview_separate(project: str, request: Revision):
    return footage_review.propose(studio.writable(project, request.revision), studio.store.path.parent)


@router.post("/projects/{project}/edit-decision")
def set_edit_decision(project: str, request: EditDecision, x_studio_confirm: str = Header(default="")):
    state = studio.writable(project, request.revision)
    if x_studio_confirm.startswith("separate:"):
        try:
            draft = footage_review.propose(state, studio.store.path.parent)
        except (ValueError, OSError) as exc:
            raise Conflict("原片或剪辑已变化，请重新预览入点调整") from exc
        if (draft["separation"]["receipt"] != x_studio_confirm or
                request.model_dump(include={"cuts", "mix"}) != {k: draft[k] for k in ("cuts", "mix")}):
            raise Conflict("入点调整草稿已变化，请重新预览")
    elif x_studio_confirm.startswith(("voice-keep:", "voice-extend:")):
        options = rough_cut.VoiceFit(revision=request.revision, keep_duration=x_studio_confirm.startswith("voice-keep:"))
        try:
            draft = rough_cut.fit_voice(state, studio.store.path.parent, options)
        except (ValueError, OSError) as exc:
            raise Conflict("原片或定版旁白已变化，请重新预览剪辑") from exc
        if (draft["voice_fit"]["receipt"] != x_studio_confirm or
                request.model_dump(include={"cuts", "mix"}) != {k: draft[k] for k in ("cuts", "mix")}):
            raise Conflict("旁白适配草稿已变化，请重新预览")
    elif x_studio_confirm:
        draft = relink(state, studio.store.path.parent)
        if (draft["relink_receipt"] != x_studio_confirm or
                request.model_dump(include={"cuts", "mix"}) != {k: draft[k] for k in ("cuts", "mix")}):
            raise Conflict("同步引用的剪辑或文件已变化，请重新预览")
    save_edit(state, request)
    state["valid"]["timeline"] = []
    invalidate(state, "timeline", [0])
    after_edit(state)
    return _view(studio.store.save(state, "保存多轨剪辑" if request.cuts else "恢复分镜顺序"))


@router.post("/projects/{project}/music")
async def upload_music(project: str, request: Request, revision: int = Query(ge=0), mixing: bool = False):
    state = studio.writable(project, revision)
    if state["settings"]["audio_mode"] != "music" and not (mixing and state["settings"]["audio_mode"] in {"source", "narration"}):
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
    return _view(await run_in_threadpool(auto_delivery.save_input, studio, state, "导入背景音乐"))


@router.get("/projects/{project}/music/{key}")
def listen_music(project: str, key: str):
    path = music_path(studio.store.path.parent, project, key)
    if not path.is_file():
        raise HTTPException(404, "背景音乐文件不存在")
    checked_music(studio.store.path.parent, project, key)
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private"})


@router.post("/projects/{project}/recordings/{index}")
async def upload_recording(project: str, index: int, request: Request, revision: int = Query(ge=0)):
    state = studio.writable(project, revision)
    if not state["settings"]["voiceover"] or index not in state["valid"].get("storyboard", []):
        raise ValueError("请先完成分镜并开启项目旁白配音")
    protected(state, "voiceover", [index])
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or len(size) > 10 or int(size) > MAX_MUSIC_SIZE + 8192:
        raise HTTPException(413, "单镜录音最大 32 MiB")
    async with request.form(max_files=1, max_fields=0) as form:
        upload = form.get("file")
        if not getattr(upload, "filename", ""):
            raise ValueError("请选择一段录音")
        try:
            capacities = voice_capacities((state.get("edit_decision") or {}).get("cuts", []))
            row = await run_in_threadpool(import_recording, studio.store.path.parent, project,
                                          state["outputs"]["storyboard"][index - 1], upload.filename,
                                          await upload.read(MAX_MUSIC_SIZE + 1), limit=capacities.get(index))
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
    merge_output(state, "voiceover", [row], [index])
    state.get("voice_approvals", {}).pop(str(index), None)
    after_edit(state, "voiceover", index)
    try:
        return _view(await run_in_threadpool(auto_delivery.save_input, studio, state, f"导入第 {index} 镜旁白录音", shots=[index]))
    except Conflict:
        media_path(studio.store.path.parent, project, row["audio_url"].removeprefix("studio-speech://")).unlink(missing_ok=True)
        raise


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
    return _view(await run_in_threadpool(auto_delivery.save_input, studio, state, f"导入第 {index} 镜视频", shots=[index]))


@router.get("/projects/{project}/media/{filename}")
def download_media(project: str, filename: str):
    root = studio.store.path.parent
    path = media_path(root, project, filename)
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "素材不存在")
    if not recorded_media_available(root, studio.store.get(project), filename):
        raise Conflict("项目媒体内容与保存的版本不符，请刷新项目后核对")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"})


@router.post("/projects/{project}/playback/{filename}")
def playback(project: str, filename: str):
    try:
        return {"key": playback_copy(studio.store.path.parent, studio.get(project), filename)}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/projects/{project}/chat")
def chat(project: str, request: Message, http_request: Request):
    if trial := experiments.trial_command(request.message, request.selected_nodes, request.selected_shots):
        state = studio.writable(project, request.revision)
        return {"plan_trial": experiments.chat_trial(studio, state, trial)}
    if (number := round_request(request.message)) is not None:
        state = studio.writable(project, request.revision)
        task = state.get("director_task")
        if not task:
            raise ValueError("当前项目没有可查看的导演任务")
        count = len(task["attempts"])
        if not 1 <= number <= count:
            raise ValueError(f"当前导演任务共有 {count} 轮计划，请核对轮次")
        return {"task_round": {"task_id": task["id"], "revision": state["revision"], "number": number}}
    if file_check_command(request.message):
        return {"files": check_files(project, request)}
    if studio_delivery.package_command(request.message):
        return {"delivery_check": check_delivery(project, request)}
    if command := auto_delivery.command(request.message):
        proposal = auto_delivery.offer(studio.writable(project, request.revision))
        if command == "cancel" and not (proposal and proposal["enabled"]):
            raise ValueError("当前没有开启自动交付，无需取消")
        if not proposal:
            raise ValueError("当前没有等待素材或人工确认的本地 MP4 任务，请先预览交付计划")
        return {"auto_delivery": proposal}
    state = studio.writable(project, request.revision)
    if proposal := assembly.from_chat(studio.store.path.parent, state, request.message, request.goal_limits):
        return {"assembly": proposal}
    _guard(request.use_llm)
    if retry_command(request.message):
        return _retry_preview(state)
    memory_reply = update_memory(state, request.message)
    if memory_reply is not None:
        state["history"] += [{"role": "user", "content": request.message, "memory": True},
                             {"role": "assistant", "content": memory_reply, "memory": True}]
        return {"project": _view(studio.store.save(state, "项目记忆"))}
    if sequence := rehearsal(request.message, state, request.selected_shots):
        return {"rehearsal": sequence}
    if re.fullmatch(r"(?:请|帮我)?(?:按|根据)(?:成片)?退回意见(?:修改|返修|调整|修正)[。！!]?", request.message.strip()):
        task = state.get("director_task") or {}
        feedback = task.get("rework")
        if not feedback:
            raise ValueError("当前没有待处理的成片退回意见。可直接指定镜头和调整内容")
        note = feedback["note"]
        if draft := propose_edit(note, state, studio.store.path.parent):
            if any(c["scene_index"] not in task["delivery_shots"] for c in draft["cuts"]):
                raise ValueError("退回意见包含原交付范围以外的镜头，请在剪辑台单独确认")
            return {"edit_proposal": draft}
        changes = feedback_edits(note, state, film_shots(state))
        if not changes:
            raise ValueError("没有可直接采用的修改。请指定剪辑顺序，或给出镜号和新文案，例如“第 2 镜字幕改为「明早见」”")
        plan = Plan(revision=state["revision"], nodes=[], settings=state["settings"],
                    scene_indexes=sorted({c.scene_index for c in changes}), changes=changes, message=request.message,
                    reply=f"根据 v{feedback['revision']} 的退回意见拟定了 {len(changes)} 处文字修改。"
                          "本次只保存文案，保留原片和任务。继续时重新核对交付与定版要求。")
        return {**studio.preview(state, plan), "feedback_revision": feedback["revision"]}
    command_text, delivery = finishing.split_request(request.message, request.goal_limits)
    follow = {"delivery": delivery} if delivery else {}
    if delivery and (draft := finishing.text_plan(command_text, state, delivery)):
        return {**studio.preview(state, draft), **follow}
    if match := clip_planning.match_command(command_text, request.revision, request.selected_shots):
        return {"matches": {**clip_planning.recommend(studio.store.path.parent, state, match), **follow}}
    if adoption := propose_clip(command_text, state, studio.store.path.parent):
        manifest = delivery.deliverable == "manifest" if delivery else "剪辑清单" in request.message
        return {"adoption": {**adoption, **follow}, "manifest": manifest}
    if draft := propose_edit(command_text, state, studio.store.path.parent):
        if delivery:
            if draft.get("voice_fit") and delivery.audio == "source":
                raise ValueError("按定版旁白剪辑与不使用旁白的交付要求冲突，请核对声音方式")
            if draft.get("mix_changes") and delivery.audio != "auto":
                proposed = draft["mix"] or draft["mix_changes"]["before"]
                if bool(proposed["narration"]) != (delivery.audio == "narration"):
                    raise ValueError("旁白音量与交付要求冲突，请核对混音后再试")
            draft.update(delivery=delivery, manifest=delivery.deliverable == "manifest", instruction=request.message)
        return {"edit_proposal": draft}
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
            command["design"] = {**draft.model_dump(), **_asset_estimate(state, artwork_preview(state, draft, studio.store.path.parent))}
        current = studio.store.save(state, "导演整理素材")
        return {"project": _view(current), **command}
    if branch := resume_steps(request.message, request.selected_shots, request.selected_nodes):
        return resume_preview(project, ResumePreview(revision=request.revision, **branch))
    if batch := resume_shots(request.message, request.selected_shots):
        return resume_preview(project, ResumePreview(revision=request.revision, scene_indexes=batch[0], through=batch[1]))
    through = resume_through(request.message)
    if (through or resume_command(request.message)) and state["run"] and (
            state["run"]["status"] in ("paused", "failed") and state["run"]["pending"]):
        return resume_preview(project, ResumePreview(revision=request.revision, through=through or ""))
    if through and not resume_command(request.message):
        raise ValueError("当前没有可分步继续的任务。请先选择要调试的画布步骤")
    completed = [key for key, value in status(state).items() if value == "success"]
    media = media_observation(state, studio.store.path.parent)
    review = assess(state, studio.store.path.parent, media=media)
    media["suggestions"] = {i: len(review["clip_matches"][i]) for i in media["missing"] if i in review["clip_matches"]}
    context = dict(**state["settings"], history=[m for m in state["history"] if not m.get("memory")],
                   memory=state["memory"], memory_context=state.get("memory_context", {}),
                   completed=completed, valid=state["valid"],
                   image_limit=media_capabilities()["images"], video_limit=media_capabilities()["videos"],
                   _video_defaults=rack.video_defaults(), can_configure=_local(http_request),
                   selected_nodes=request.selected_nodes, selected_shots=request.selected_shots,
                   director_task=task_observation(state), media_status=media,
                   autonomous=request.autonomous, voice_approvals=state.get("voice_approvals"),
                   has_edit=bool(state.get("edit_decision")), mix=(state.get("edit_decision") or {}).get("mix"),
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
                 "director_task": "导演任务", "media_status": "用片与验收记录",
                 **{k: s.label for k, s in BY_ID.items()}}
        answer["reply"] = "已查阅" + "、".join(names[k] for k in context["inspected"]) + "。" + answer["reply"]
    settings = Settings.model_validate({**state["settings"], **{
        k: answer[k] for k in state["settings"] if k in answer
    }})
    for field in ("duration_seconds", "scene_count", "ratio", "style", "audience", "audio_mode"):
        if state["settings"][field] != getattr(settings, field):
            settings.design_sources[field] = "text"
    configure_frames = answer.get("configure_frames", False)
    goal = None
    frame_review = "video_generation" in answer["nodes"] and needs_frame_review(request.message)
    if frame_review and request.autonomous is False:
        raise ValueError("先审阅参考帧再制作片段需要导演跟进验收，请开启跟进或先单独审阅参考帧")
    if answer["nodes"] and request.autonomous is not False:
        endpoint = "steps"
        if answer.get("export_mode", "mock") != "mock":
            endpoint = "mp4"
        elif "video_integration" in answer["nodes"]:
            endpoint = "manifest"
        elif answer.get("local_speech") and answer["nodes"][-1] == "voiceover":
            endpoint = "audition"
        goal = DirectorGoal(deliverable=endpoint, forbidden=task_constraints(request.message, context, answer["scene_indexes"]),
                            allow_gaps=answer.get("allow_gaps", False),
                            require_frame_review=frame_review,
                            require_voice_review=endpoint == "mp4" and answer.get("require_voice_review", False),
                            require_review=endpoint == "mp4" and answer.get("require_review", False))
    plan = Plan(revision=request.revision, message=request.message,
                goal=goal, goal_limits=request.goal_limits,
                use_llm=request.use_llm and not configure_frames and not answer.get("local_video_plan"),
                configure_frames=configure_frames, tail_only=answer.get("tail_only", False),
                settings=settings, nodes=answer["nodes"],
                pause_after=answer.get("pause_after", ""),
                scene_indexes=answer["scene_indexes"], reply=answer["reply"], instruction=answer["instruction"],
                changes=answer.get("changes", []), reuse_valid=answer.get("reuse_valid", False),
                video_choice=answer.get("video_choice"), video_choices=answer.get("video_choices", {}),
                video_budget_fen=answer.get("video_budget_fen"), keep_existing_video=answer.get("keep_existing_video", False),
                export_resolution=answer.get("export_resolution", "auto"),
                export_mode=answer.get("export_mode", "mock"),
                local_speech=answer.get("local_speech", False) and "voiceover" in answer["nodes"])
    if not plan.nodes and not plan.changes and not plan.configure_frames:
        if answer.get("observation"):
            if auto_delivery.retain(state):
                plan.reply += "\n已开启一次自动交付。补齐原片和所需确认后，将在本机导出一版 MP4。"
            elif "自动交付" in request.message:
                plan.reply += "\n当前未开启自动交付。"
        state["history"] += [{"role": "user", "content": request.message},
                             {"role": "assistant", "content": plan.reply, "calls": calls}]
        return {"project": _view(studio.store.save(state, "导演对话"))}
    return {**studio.preview(state, plan), "planning_calls": calls}


@router.post("/projects/{project}/preview")
def estimate(project: str, plan: Plan):
    _guard(plan.use_llm)
    return studio.preview(studio.get(project), plan)


@router.post("/projects/{project}/run")
def run(project: str, plan: Plan, x_studio_confirm: str = Header(default="")):
    _guard(plan.use_llm)
    return _view(studio.start(project, plan, x_studio_confirm))


@router.post("/projects/{project}/pause")
def pause(project: str):
    return studio.cancel(project)


def _resume_plan(project: str, payload: ResumePreview):
    state = studio.writable(project, payload.revision)
    plan = resume_plan(state, payload.scene_indexes, payload.nodes)
    _guard(plan.use_llm)
    if payload.through:
        # A saved input, a gate or a changed edit may have removed the first
        # pending step. Pick from the effective schedule, never the raw list.
        original = studio.preview(state, plan)
        available = list(original["scopes"])
        if not available and payload.through == "next":
            return state, plan
        stop = available[0] if payload.through == "next" else payload.through
        if stop not in available:
            raise ValueError("指定断点不在原任务当前可执行的步骤中，请先预览剩余步骤")
        if stop != available[-1]:
            plan = plan.model_copy(update={"pause_after": stop})
    return state, plan


@router.post("/projects/{project}/resume-preview")
def resume_preview(project: str, payload: ResumePreview):
    state, plan = _resume_plan(project, payload)
    return studio.preview(state, plan)


def _retry_preview(state, source=None, line=None):
    target, voice, plan = goals.retry_plan(state, source, line)
    estimate = studio.preview(state, plan)
    if not estimate.get("return_to") or estimate["scopes"] != {target["node"]: target["scope"]}:
        raise Conflict("单步重试会改变原任务或扩大镜头范围，请重新预览剩余步骤")
    return {**estimate, "retry_revision": target["revision"], "retry_voice": voice}


@router.post("/projects/{project}/retry-preview")
def retry_preview(project: str, payload: RetryPreview):
    return _retry_preview(studio.writable(project, payload.revision), payload.source, payload.line)


@router.post("/projects/{project}/delivery-preview")
def delivery_preview(project: str, payload: DeliveryPreview):
    state = studio.writable(project, payload.revision)
    if finishing.can_continue(state, payload.delivery):
        return resume_preview(project, ResumePreview(revision=payload.revision))
    return studio.preview(state, finishing.local_plan(state, payload.delivery))


@router.post("/projects/{project}/resume")
def resume(project: str, payload: ResumePreview):
    _, plan = _resume_plan(project, payload)
    return _view(studio.start(project, plan))
