"""HTTP and CLI entrypoint for the LangGraph workflow."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Any
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from graphs.graph import call_retry_loop_node, init_workflow_node, main_graph
from graphs.nodes.asset_management_node import asset_management_node
from graphs.nodes.extract_elements_node import extract_elements_node
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.script_gen_node import script_gen_node
from graphs.nodes.storyboard_node import storyboard_node
from graphs.nodes.video_integration_node import video_integration_node
from graphs.state import AssetItem, GlobalState, GraphInput, GraphOutput, HumanFeedback, StageName
from services.json_utils import to_plain_data
from services.assets import get_asset_library_service
from settings import get_settings


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except AttributeError:
    pass

TIMEOUT_SECONDS = 900
HEADER_X_RUN_ID = "x-run-id"


STAGE_ORDER: list[StageName] = [
    "script_gen",
    "extract_elements",
    "storyboard",
    "generate_ref_images",
    "retry_loop",
    "video_integration",
    "asset_management",
]


class StageRerunRequest(BaseModel):
    state: dict[str, Any] = Field(..., description="上次运行输出的完整状态或 asset_library.items")
    stage: StageName = Field(..., description="从哪个阶段开始重跑")
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    target_scene_indexes: list[int] = Field(default_factory=list)


class AssetRegisterRequest(BaseModel):
    asset_library_path: str = ""
    uploaded_assets: list[AssetItem] = Field(default_factory=list)


class GraphService:
    def __init__(self) -> None:
        self.running_tasks: dict[str, asyncio.Task] = {}

    async def run(self, payload: dict[str, Any], *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or uuid4().hex
        logger.info("starting workflow run_id=%s", run_id)
        try:
            result = await main_graph.ainvoke(
                payload,
                config={"configurable": {"thread_id": run_id}},
            )
            result = to_plain_data(result)
            if isinstance(result, dict):
                result["run_id"] = run_id
            return result
        finally:
            self.running_tasks.pop(run_id, None)

    async def stream(self, payload: dict[str, Any], *, run_id: str | None = None):
        run_id = run_id or uuid4().hex
        async for event in main_graph.astream(
            payload,
            config={"configurable": {"thread_id": run_id}},
            stream_mode="updates",
        ):
            yield f"event: message\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

    async def rerun_from_stage(self, request: StageRerunRequest, *, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or uuid4().hex
        state_payload = request.state
        if isinstance(request.state.get("items"), dict):
            state_payload = request.state["items"]
        elif isinstance(request.state.get("asset_library"), dict) and isinstance(request.state["asset_library"].get("items"), dict):
            state_payload = request.state["asset_library"]["items"]
        state = GlobalState.model_validate(
            {
                **state_payload,
                "resume_from_stage": request.stage,
                "human_feedback": [
                    *state_payload.get("human_feedback", []),
                    *[item.model_dump() for item in request.human_feedback],
                ],
                "target_scene_indexes": request.target_scene_indexes or state_payload.get("target_scene_indexes", []),
            }
        )

        init_update = init_workflow_node(state)
        state = _merge_state(state, init_update)
        node_map = {
            "script_gen": script_gen_node,
            "extract_elements": extract_elements_node,
            "storyboard": storyboard_node,
            "generate_ref_images": generate_ref_images_node,
            "retry_loop": call_retry_loop_node,
            "video_integration": video_integration_node,
            "asset_management": asset_management_node,
        }
        start_index = STAGE_ORDER.index(request.stage)
        for stage in STAGE_ORDER[start_index:]:
            update = node_map[stage](state)
            state = _merge_state(state, update)

        result = to_plain_data(state.model_dump())
        result["run_id"] = run_id
        return result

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
app = FastAPI(title="Video Agent Workflow")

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


def _merge_state(state: GlobalState, update: dict[str, Any]) -> GlobalState:
    data = state.model_dump()
    data.update(to_plain_data(update))
    return GlobalState.model_validate(data)


@app.post("/run")
async def http_run(request: Request) -> dict[str, Any]:
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    try:
        payload = await request.json()
        GraphInput.model_validate(payload)
        task = asyncio.create_task(service.run(payload, run_id=run_id))
        service.running_tasks[run_id] = task
        return await asyncio.wait_for(task, timeout=TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        service.cancel(run_id)
        raise HTTPException(status_code=504, detail=f"workflow timeout after {TIMEOUT_SECONDS}s") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("workflow failed run_id=%s", run_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/stream_run")
async def http_stream_run(request: Request):
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    try:
        payload = await request.json()
        GraphInput.model_validate(payload)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    return StreamingResponse(service.stream(payload, run_id=run_id), media_type="text/event-stream")


@app.post("/cancel/{run_id}")
async def http_cancel(run_id: str) -> dict[str, Any]:
    return service.cancel(run_id)


@app.post("/rerun_stage")
async def http_rerun_stage(request: Request) -> dict[str, Any]:
    run_id = request.headers.get(HEADER_X_RUN_ID) or uuid4().hex
    try:
        payload = StageRerunRequest.model_validate(await request.json())
        return await service.rerun_from_stage(payload, run_id=run_id)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    except Exception as exc:
        logger.exception("stage rerun failed run_id=%s", run_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/assets/register")
async def http_register_assets(payload: AssetRegisterRequest) -> dict[str, Any]:
    assets = get_asset_library_service().load_assets(
        library_path=payload.asset_library_path,
        uploaded_assets=payload.uploaded_assets,
    )
    return {"assets": [item.model_dump() for item in assets], "count": len(assets)}


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "llm_provider": settings.llm.provider}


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
