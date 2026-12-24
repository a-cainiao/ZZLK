"""Studio HTTP server and standalone LangGraph command-line runner."""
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

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from pydantic import BaseModel, Field

from settings import get_settings

# Read .env before constructing the Studio singleton, its database, and its
# preview signer. The mock launcher sets PYTHON_DOTENV_DISABLED before import.
settings = get_settings()

from api.local_edit import router as local_edit_router
from api.studio import router as studio_router
from api.canvas import router as canvas_router
from graphs.graph import main_graph
from graphs.stages import StageExecutionError
from graphs.state import AssetItem
from services.assets import get_asset_library_service
from services.json_utils import to_plain_data
from services.logging_utils import configure_logging, reset_run_id, set_run_id
from services.object_storage import get_object_storage_service
from services.storage import check_mysql, check_redis, persist_asset_items, persist_workflow_snapshot
from workflow_labels import stage_label


try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except AttributeError:
    pass

HEADER_X_RUN_ID = "x-run-id"


class AssetRegisterRequest(BaseModel):
    asset_library_path: str = ""
    uploaded_assets: list[AssetItem] = Field(default_factory=list)


configure_logging(
    level=settings.logging.level,
    log_dir=settings.logging.dir,
    to_file=settings.logging.to_file,
    max_bytes=settings.logging.max_bytes,
    backup_count=settings.logging.backup_count,
)
app = FastAPI(title="Video Agent Workflow")
app.include_router(studio_router)
app.include_router(canvas_router)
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


def _require_oss_storage():
    object_storage = get_object_storage_service()
    if not object_storage.oss_enabled:
        raise HTTPException(status_code=503, detail="OBJECT_STORAGE_PROVIDER=oss is required")
    return object_storage


def _safe_upload_filename(filename: str | None) -> str:
    name = (filename or "upload.bin").replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    return name or "upload.bin"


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


async def run_flow(payload: dict[str, Any]) -> dict[str, Any]:
    """Run the command-line graph, including its optional MySQL snapshots."""
    run_id = uuid4().hex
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
        reset_run_id(token)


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
        output = asyncio.run(run_flow(parse_input(args.i)))
        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
