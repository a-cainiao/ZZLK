"""HTTP and CLI entrypoint for the LangGraph workflow."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from loguru import logger
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from graphs.graph import init_workflow_node, main_graph
from graphs.stages import WORKFLOW_STAGE_ORDER, STAGE_NODE_MAP, StageExecutionError, run_stage_node
from workflow_labels import stage_label
from graphs.state import AssetItem, GlobalState, GraphInput, GraphOutput, HumanFeedback, StageModelConfig, StageName
from services.json_utils import to_plain_data
from services.assets import get_asset_library_service
from services.logging_utils import configure_logging, reset_run_id, set_run_id
from services.object_storage import get_object_storage_service
from services.storage import check_mysql, check_redis, persist_asset_items, persist_workflow_snapshot
from settings import get_settings
from api.studio import router as studio_router
from api.local_edit import router as local_edit_router


try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except AttributeError:
    pass

TIMEOUT_SECONDS = 900
HEADER_X_RUN_ID = "x-run-id"


class StageRerunRequest(BaseModel):
    state: dict[str, Any] = Field(..., description="上次运行输出的完整状态或 asset_library.items")
    stage: StageName = Field(..., description="从哪个阶段开始重跑")
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    target_scene_indexes: list[int] = Field(default_factory=list)
    model_configs: dict[StageName, StageModelConfig] = Field(default_factory=dict)
    state_patch: dict[str, Any] = Field(default_factory=dict, description="人工编辑后的状态覆盖，例如 outline/story/storyboard")
    stage_input: dict[str, Any] = Field(default_factory=dict, description="本次节点运行的显式入参，会覆盖 state")


class StageRunRequest(BaseModel):
    state: dict[str, Any] = Field(default_factory=dict, description="当前工作流状态，首次运行可传 GraphInput")
    stage: StageName = Field(..., description="只执行这一个节点")
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    target_scene_indexes: list[int] = Field(default_factory=list)
    model_configs: dict[StageName, StageModelConfig] = Field(default_factory=dict)
    state_patch: dict[str, Any] = Field(default_factory=dict, description="人工编辑后的状态覆盖，例如 outline/story/storyboard")
    stage_input: dict[str, Any] = Field(default_factory=dict, description="本次节点运行的显式入参，会覆盖 state")


class AssetRegisterRequest(BaseModel):
    asset_library_path: str = ""
    uploaded_assets: list[AssetItem] = Field(default_factory=list)


class GraphService:
    def __init__(self) -> None:
        self.running_tasks: dict[str, asyncio.Task] = {}

    async def run(self, payload: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or uuid4().hex
        token = set_run_id(run_id)
        started_at = perf_counter()
        logger.info("工作流开始")
        try:
            _persist_snapshot(run_id=run_id, status="running", request_payload=payload)
            result = await main_graph.ainvoke(
                payload,
                config={"configurable": {"thread_id": run_id}},
            )
            result = to_plain_data(result)
            if isinstance(result, dict):
                result["run_id"] = run_id
                logger.info(
                    "工作流完成 duration_ms={} final_video={} quality_passed={}",
                    round((perf_counter() - started_at) * 1000, 2),
                    bool(result.get("final_video_url")),
                    (result.get("quality_report") or {}).get("is_passed"),
                )
                _persist_snapshot(run_id=run_id, status="success", request_payload=payload, result_payload=result)
            return result
        except StageExecutionError as exc:
            logger.warning("工作流阶段失败 run_id={} stage={} stage_name={}", run_id, exc.execution.stage, stage_label(exc.execution.stage))
            result = _failure_result(run_id=run_id, stage_error=exc)
            _persist_snapshot(run_id=run_id, status="failed", request_payload=payload, result_payload=result)
            return result
        except Exception as exc:
            _persist_snapshot(
                run_id=run_id,
                status="failed",
                request_payload=payload,
                result_payload={"run_id": run_id, "error": str(exc)},
            )
            raise
        finally:
            self.running_tasks.pop(run_id, None)
            reset_run_id(token)

    async def stream(self, payload: dict[str, Any], *, run_id: str | None = None):
        run_id = run_id or uuid4().hex
        token = set_run_id(run_id)
        started_at = perf_counter()
        logger.info("流式工作流开始")
        try:
            _persist_snapshot(run_id=run_id, status="running", request_payload=payload)
            snapshot = dict(payload)
            async for event in main_graph.astream(
                payload,
                config={"configurable": {"thread_id": run_id}},
                stream_mode="updates",
            ):
                if isinstance(event, dict):
                    nodes = ",".join(f"{node}({stage_label(node)})" for node in event)
                    logger.info("流式事件 nodes={}", nodes)
                    for update in event.values():
                        if isinstance(update, dict):
                            snapshot.update(to_plain_data(update))
                yield f"event: message\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
            logger.info("流式工作流完成 duration_ms={}", round((perf_counter() - started_at) * 1000, 2))
            _persist_snapshot(run_id=run_id, status="success", request_payload=payload, result_payload=snapshot)
        except Exception as exc:
            _persist_snapshot(
                run_id=run_id,
                status="failed",
                request_payload=payload,
                result_payload={"run_id": run_id, "error": str(exc)},
            )
            raise
        finally:
            reset_run_id(token)

    async def stream_single_stage(self, request: StageRunRequest, *, run_id: str | None = None):
        run_id = run_id or uuid4().hex
        token = set_run_id(run_id)
        started_at = perf_counter()
        stage = request.stage
        logger.info("流式单节点运行开始 stage={} stage_name={}", stage, stage_label(stage))
        yield _sse("stage_start", {"run_id": run_id, "stage": stage})
        try:
            state = _build_state(
                request.state,
                human_feedback=request.human_feedback,
                target_scene_indexes=request.target_scene_indexes,
                model_configs=request.model_configs,
                state_patch=request.state_patch,
                stage_input=request.stage_input,
            )
            _persist_snapshot(
                run_id=run_id,
                status="running",
                request_payload=to_plain_data(state.model_dump()),
            )
            init_update = init_workflow_node(state)
            state = _merge_state(state, init_update)
            yield _sse("stage_update", {"run_id": run_id, "stage": "init", "update": to_plain_data(init_update)})

            if stage != "init":
                yield _sse("stage_update", {"run_id": run_id, "stage": stage, "status": "running"})
                try:
                    update = run_stage_node(stage, STAGE_NODE_MAP[stage], state)
                    state = _merge_state(state, update)
                    yield _sse("stage_update", {"run_id": run_id, "stage": stage, "update": to_plain_data(update)})
                except StageExecutionError as exc:
                    state = _merge_state(state, {"stage_status": exc.stage_status})
                    result = to_plain_data(state.model_dump())
                    result["run_id"] = run_id
                    result["error"] = str(exc)
                    _persist_snapshot(run_id=run_id, status="failed", request_payload=request.state, result_payload=result)
                    yield _sse("stage_error", {"run_id": run_id, "stage": stage, "error": str(exc), "result": result})
                    return

            result = to_plain_data(state.model_dump())
            result["run_id"] = run_id
            logger.info(
                "流式单节点运行完成 stage={} stage_name={} duration_ms={}",
                stage,
                stage_label(stage),
                round((perf_counter() - started_at) * 1000, 2),
            )
            _persist_snapshot(run_id=run_id, status="success", request_payload=request.state, result_payload=result)
            yield _sse("stage_complete", {"run_id": run_id, "stage": stage, "result": result})
        except Exception as exc:
            logger.exception("流式单节点运行失败 run_id={} stage={} stage_name={}", run_id, stage, stage_label(stage))
            _persist_snapshot(
                run_id=run_id,
                status="failed",
                request_payload=request.state,
                result_payload={"run_id": run_id, "error": str(exc)},
            )
            yield _sse("error", {"run_id": run_id, "stage": stage, "error": str(exc)})
        finally:
            reset_run_id(token)

    async def rerun_from_stage(self, request: StageRerunRequest, *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or uuid4().hex
        token = set_run_id(run_id)
        started_at = perf_counter()
        stage = request.stage
        logger.info("阶段重跑开始 stage={} stage_name={}", stage, stage_label(stage))
        try:
            state = _build_state(
                request.state,
                human_feedback=request.human_feedback,
                target_scene_indexes=request.target_scene_indexes,
                model_configs=request.model_configs,
                state_patch=request.state_patch,
                stage_input=request.stage_input,
                resume_from_stage=stage,
            )
            _persist_snapshot(
                run_id=run_id,
                status="running",
                request_payload=to_plain_data(state.model_dump()),
            )

            init_update = init_workflow_node(state)
            state = _merge_state(state, init_update)
            if stage == "init":
                start_index = 0
            else:
                start_index = WORKFLOW_STAGE_ORDER.index(stage)
            for stage in WORKFLOW_STAGE_ORDER[start_index:]:
                try:
                    update = run_stage_node(stage, STAGE_NODE_MAP[stage], state)
                    state = _merge_state(state, update)
                except StageExecutionError as exc:
                    state = _merge_state(state, {"stage_status": exc.stage_status})
                    result = to_plain_data(state.model_dump())
                    result["run_id"] = run_id
                    result["error"] = str(exc)
                    _persist_snapshot(run_id=run_id, status="failed", request_payload=request.state, result_payload=result)
                    return result

            result = to_plain_data(state.model_dump())
            result["run_id"] = run_id
            logger.info(
                "阶段重跑完成 duration_ms={} final_video={} quality_passed={}",
                round((perf_counter() - started_at) * 1000, 2),
                bool(result.get("final_video_url")),
                (result.get("quality_report") or {}).get("is_passed"),
            )
            _persist_snapshot(run_id=run_id, status="success", request_payload=request.state, result_payload=result)
            return result
        except Exception as exc:
            _persist_snapshot(
                run_id=run_id,
                status="failed",
                request_payload=request.state,
                result_payload={"run_id": run_id, "error": str(exc)},
            )
            raise
        finally:
            reset_run_id(token)

    async def run_single_stage(self, request: StageRunRequest, *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or uuid4().hex
        token = set_run_id(run_id)
        started_at = perf_counter()
        stage = request.stage
        logger.info("单节点运行开始 stage={} stage_name={}", stage, stage_label(stage))
        try:
            state = _build_state(
                request.state,
                human_feedback=request.human_feedback,
                target_scene_indexes=request.target_scene_indexes,
                model_configs=request.model_configs,
                state_patch=request.state_patch,
                stage_input=request.stage_input,
            )
            _persist_snapshot(
                run_id=run_id,
                status="running",
                request_payload=to_plain_data(state.model_dump()),
            )
            init_update = init_workflow_node(state)
            state = _merge_state(state, init_update)

            if stage != "init":
                try:
                    update = run_stage_node(stage, STAGE_NODE_MAP[stage], state)
                    state = _merge_state(state, update)
                except StageExecutionError as exc:
                    state = _merge_state(state, {"stage_status": exc.stage_status})
                    result = to_plain_data(state.model_dump())
                    result["run_id"] = run_id
                    result["error"] = str(exc)
                    _persist_snapshot(run_id=run_id, status="failed", request_payload=request.state, result_payload=result)
                    return result

            result = to_plain_data(state.model_dump())
            result["run_id"] = run_id
            logger.info(
                "单节点运行完成 stage={} stage_name={} duration_ms={} update_keys={}",
                stage,
                stage_label(stage),
                round((perf_counter() - started_at) * 1000, 2),
                ",".join(result.keys()),
            )
            _persist_snapshot(run_id=run_id, status="success", request_payload=request.state, result_payload=result)
            return result
        except Exception as exc:
            _persist_snapshot(
                run_id=run_id,
                status="failed",
                request_payload=request.state,
                result_payload={"run_id": run_id, "error": str(exc)},
            )
            raise
        finally:
            reset_run_id(token)

    def cancel(self, run_id: str) -> dict[str, Any]:
        task = self.running_tasks.get(run_id)
        if task is None:
            return {"status": "not_found", "run_id": run_id}
        if task.done():
            return {"status": "already_completed", "run_id": run_id}
        task.cancel()
        return {"status": "cancel_requested", "run_id": run_id}


service = GraphService()
settings = get_settings()
configure_logging(
    level=settings.logging.level,
    log_dir=settings.logging.dir,
    to_file=settings.logging.to_file,
    max_bytes=settings.logging.max_bytes,
    backup_count=settings.logging.backup_count,
)
app = FastAPI(title="Video Agent Workflow")
app.include_router(studio_router)
app.include_router(local_edit_router)

_cors_origins = [
    item.strip()
    for item in os.getenv("BACKEND_CORS_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
    if item.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started_at = perf_counter()
    run_id = request.headers.get(HEADER_X_RUN_ID) or "-"
    token = set_run_id(run_id)
    try:
        response = await call_next(request)
        logger.info(
            "HTTP 请求完成 method={} path={} status={} duration_ms={}",
            request.method,
            request.url.path,
            response.status_code,
            round((perf_counter() - started_at) * 1000, 2),
        )
        return response
    except Exception:
        logger.exception(
            "HTTP 请求失败 method={} path={} duration_ms={}",
            request.method,
            request.url.path,
            round((perf_counter() - started_at) * 1000, 2),
        )
        raise
    finally:
        reset_run_id(token)


def _merge_state(state: GlobalState, update: dict[str, Any]) -> GlobalState:
    data = state.model_dump()
    data.update(to_plain_data(update))
    return GlobalState.model_validate(data)


def _failure_result(*, run_id: str, stage_error: StageExecutionError) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "final_video_url": "",
        "quality_report": {
            "overall_score": 0.0,
            "is_passed": False,
            "details": str(stage_error),
            "failed_scene_indexes": [],
        },
        "asset_library": {},
        "stage_status": to_plain_data(stage_error.stage_status),
        "error": str(stage_error),
    }


def _persist_snapshot(
    *,
    run_id: str,
    status: str,
    request_payload: dict[str, Any],
    result_payload: dict[str, Any] | None = None,
) -> None:
    persist_workflow_snapshot(
        run_id=run_id,
        status=status,
        request_payload=to_plain_data(request_payload),
        result_payload=to_plain_data(result_payload or {}),
    )


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _require_oss_storage():
    object_storage = get_object_storage_service()
    if not object_storage.oss_enabled:
        raise HTTPException(status_code=503, detail="OBJECT_STORAGE_PROVIDER=oss is required")
    return object_storage


def _safe_upload_filename(filename: str | None) -> str:
    name = (filename or "upload.bin").replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    return name or "upload.bin"


def _extract_state_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if "user_request" in payload:
        return payload
    if isinstance(payload.get("items"), dict):
        return payload["items"]
    if isinstance(payload.get("asset_library"), dict) and isinstance(payload["asset_library"].get("items"), dict):
        return payload["asset_library"]["items"]
    return payload


def _build_state(
    payload: dict[str, Any],
    *,
    human_feedback: list[HumanFeedback] | None = None,
    target_scene_indexes: list[int] | None = None,
    model_configs: dict[StageName, StageModelConfig] | None = None,
    state_patch: dict[str, Any] | None = None,
    stage_input: dict[str, Any] | None = None,
    resume_from_stage: StageName | None = None,
) -> GlobalState:
    stage_input = stage_input or {}
    state_payload = {
        **_extract_state_payload(payload),
        **(state_patch or {}),
        **stage_input,
    }
    if not state_payload.get("user_request"):
        state_payload["user_request"] = (
            stage_input.get("user_request")
            or stage_input.get("request")
            or state_payload.get("outline")
            or state_payload.get("story")
            or "单节点运行"
        )
    feedback_items = [
        *state_payload.get("human_feedback", []),
        *[item.model_dump() for item in human_feedback or []],
    ]
    merged_model_configs = {
        **state_payload.get("model_configs", {}),
        **to_plain_data(model_configs or {}),
    }
    state_payload.update(
        {
            "human_feedback": feedback_items,
            "model_configs": merged_model_configs,
            "target_scene_indexes": target_scene_indexes or state_payload.get("target_scene_indexes", []),
        }
    )
    if resume_from_stage:
        state_payload["resume_from_stage"] = resume_from_stage
    return GlobalState.model_validate(state_payload)


@app.post("/run")
async def http_run(request: Request) -> dict[str, Any]:
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    token = set_run_id(run_id)
    try:
        payload = await request.json()
        graph_input = GraphInput.model_validate(payload)
        logger.info(
            "收到完整运行请求 user_request_len={} has_asset_library_path={} uploaded_assets={} feedback_items={}",
            len(graph_input.user_request),
            bool(graph_input.asset_library_path),
            len(graph_input.uploaded_assets),
            len(graph_input.human_feedback),
        )
        task = asyncio.create_task(service.run(payload, run_id=run_id))
        service.running_tasks[run_id] = task
        return await asyncio.wait_for(task, timeout=TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        service.cancel(run_id)
        raise HTTPException(status_code=504, detail=f"workflow timeout after {TIMEOUT_SECONDS}s") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("工作流失败 run_id={}", run_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        reset_run_id(token)


@app.post("/stream_run")
async def http_stream_run(request: Request):
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    token = set_run_id(run_id)
    try:
        payload = await request.json()
        graph_input = GraphInput.model_validate(payload)
        logger.info("收到流式运行请求 user_request_len={}", len(graph_input.user_request))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    finally:
        reset_run_id(token)
    return StreamingResponse(service.stream(payload, run_id=run_id), media_type="text/event-stream")


@app.post("/cancel/{run_id}")
async def http_cancel(run_id: str) -> dict[str, Any]:
    token = set_run_id(run_id)
    try:
        result = service.cancel(run_id)
        logger.info("收到取消请求 status={}", result["status"])
        return result
    finally:
        reset_run_id(token)


@app.post("/rerun_stage")
async def http_rerun_stage(request: Request) -> dict[str, Any]:
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    token = set_run_id(run_id)
    try:
        payload = StageRerunRequest.model_validate(await request.json())
        logger.info(
            "收到阶段重跑请求 stage={} stage_name={} feedback_items={} target_scene_indexes={}",
            payload.stage,
            stage_label(payload.stage),
            len(payload.human_feedback),
            payload.target_scene_indexes,
        )
        return await service.rerun_from_stage(payload, run_id=run_id)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("阶段重跑失败 run_id={}", run_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        reset_run_id(token)


@app.post("/run_stage")
async def http_run_stage(request: Request) -> dict[str, Any]:
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    token = set_run_id(run_id)
    try:
        payload = StageRunRequest.model_validate(await request.json())
        logger.info(
            "收到单节点运行请求 stage={} stage_name={} feedback_items={} target_scene_indexes={} model_config_stages={}",
            payload.stage,
            stage_label(payload.stage),
            len(payload.human_feedback),
            payload.target_scene_indexes,
            list(payload.model_configs.keys()),
        )
        return await service.run_single_stage(payload, run_id=run_id)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("单节点运行失败 run_id={}", run_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        reset_run_id(token)


@app.post("/stream_run_stage")
async def http_stream_run_stage(request: Request):
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    token = set_run_id(run_id)
    try:
        payload = StageRunRequest.model_validate(await request.json())
        logger.info(
            "收到流式单节点运行请求 stage={} stage_name={} feedback_items={} target_scene_indexes={} model_config_stages={}",
            payload.stage,
            stage_label(payload.stage),
            len(payload.human_feedback),
            payload.target_scene_indexes,
            list(payload.model_configs.keys()),
        )
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("流式单节点请求解析失败 run_id={}", run_id)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_run_id(token)
    return StreamingResponse(service.stream_single_stage(payload, run_id=run_id), media_type="text/event-stream")


@app.post("/assets/register")
async def http_register_assets(payload: AssetRegisterRequest) -> dict[str, Any]:
    assets = get_asset_library_service().load_assets(
        library_path=payload.asset_library_path,
        uploaded_assets=payload.uploaded_assets,
    )
    logger.info(
        "素材注册完成 has_asset_library_path={} uploaded_assets={} resolved_assets={}",
        bool(payload.asset_library_path),
        len(payload.uploaded_assets),
        len(assets),
    )
    persist_asset_items(assets)
    return {"assets": [item.model_dump() for item in assets], "count": len(assets)}


@app.post("/storage/objects")
async def upload_storage_object(
    file: UploadFile = File(..., description="要上传到 OSS 的文件"),
    key: str | None = Form(default=None, description="相对 OBJECT_STORAGE_PREFIX 的对象键；留空则自动生成"),
) -> dict[str, Any]:
    """Upload a multipart file to the configured OSS bucket."""
    object_storage = _require_oss_storage()
    filename = _safe_upload_filename(file.filename)
    relative_key = key or f"uploads/{uuid4().hex}_{filename}"
    temp_path: Path | None = None
    total_size = 0
    try:
        descriptor, path = tempfile.mkstemp(prefix="video-agent-upload-")
        temp_path = Path(path)
        with os.fdopen(descriptor, "wb") as output:
            while chunk := await file.read(1024 * 1024):
                output.write(chunk)
                total_size += len(chunk)
        url = object_storage.upload_file(temp_path, key=relative_key)
        object_key = object_storage.qualified_key(relative_key)
        logger.info("HTTP OSS 文件上传完成 key={} filename={} size={}", object_key, filename, total_size)
        return {
            "bucket": object_storage.settings.bucket,
            "key": object_key,
            "url": url,
            "filename": filename,
            "content_type": file.content_type,
            "size": total_size,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("HTTP OSS 文件上传失败 filename={}", filename)
        raise HTTPException(status_code=502, detail=f"OSS upload failed: {exc}") from exc
    finally:
        await file.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


@app.get("/storage/objects")
async def list_storage_objects(
    prefix: str = Query(default="", description="相对 OBJECT_STORAGE_PREFIX 的筛选前缀"),
    continuation_token: str | None = Query(default=None, description="上一页返回的续传令牌"),
    max_keys: int = Query(default=100, ge=1, le=1000, description="每页对象数，最大 1000"),
) -> dict[str, Any]:
    """List a page of OSS objects using a continuation token."""
    try:
        return _require_oss_storage().list_objects(
            prefix=prefix,
            continuation_token=continuation_token,
            max_keys=max_keys,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("HTTP OSS 对象查询失败 prefix={}", prefix)
        raise HTTPException(status_code=502, detail=f"OSS list failed: {exc}") from exc


@app.get("/health")
async def health_check() -> dict[str, Any]:
    mysql_status = check_mysql()
    redis_status = check_redis()
    return {
        "status": "ok",
        "llm_provider": settings.llm.provider,
        "storage_provider": settings.storage.provider,
        "mysql": mysql_status,
        "redis": redis_status,
    }


@app.get("/graph_parameter")
async def graph_parameter() -> dict[str, Any]:
    return {
        "input_schema": GraphInput.model_json_schema(),
        "output_schema": GraphOutput.model_json_schema(),
        "code": 0,
        "msg": "",
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run video agent workflow")
    parser.add_argument("-m", choices=["http", "flow"], default="http")
    parser.add_argument("-p", type=int, default=5000, help="HTTP port")
    parser.add_argument("-i", type=str, default="", help="Input JSON or plain user request")
    return parser.parse_args()


def parse_input(input_str: str) -> dict[str, Any]:
    if not input_str:
        return {"user_request": "制作一个关于城市夜景的宣传视频"}
    try:
        parsed = json.loads(input_str)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return {"user_request": input_str}


def start_http_server(port: int) -> None:
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=False, workers=1)


if __name__ == "__main__":
    args = parse_args()
    if args.m == "http":
        start_http_server(args.p)
    elif args.m == "flow":
        output = asyncio.run(service.run(parse_input(args.i)))
        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
