"""Main LangGraph workflow."""
from __future__ import annotations

from loguru import logger
from langgraph.graph import END, StateGraph

from graphs.stages import WORKFLOW_STAGE_ORDER, build_registered_stage_node
from graphs.state import GlobalState, GraphInput, GraphOutput, StageExecution
from services.assets import get_asset_library_service
from settings import get_settings


def init_workflow_node(state: GlobalState) -> dict:
    feedback_assets = [
        asset
        for feedback in state.human_feedback
        for asset in feedback.attachments
    ]
    uploaded_assets = [*state.uploaded_assets, *feedback_assets]
    available_assets = get_asset_library_service().load_assets(
        library_path=state.asset_library_path,
        uploaded_assets=uploaded_assets,
    )
    logger.info(
        "工作流初始化完成 user_request_len={} has_asset_library_path={} uploaded_assets={} available_assets={} feedback_items={}",
        len(state.user_request),
        bool(state.asset_library_path),
        len(uploaded_assets),
        len(available_assets),
        len(state.human_feedback),
    )
    return {
        "max_retry": get_settings().workflow.max_retries,
        "available_assets": available_assets,
        "uploaded_assets": uploaded_assets,
        "stage_status": {
            **state.stage_status,
            "init": StageExecution(stage="init", status="success", message="workflow initialized"),
        },
    }


builder = StateGraph(GlobalState, input_schema=GraphInput, output_schema=GraphOutput)
builder.add_node("init", init_workflow_node)
for stage in WORKFLOW_STAGE_ORDER:
    builder.add_node(stage, build_registered_stage_node(stage))

builder.set_entry_point("init")
previous_stage = "init"
for stage in WORKFLOW_STAGE_ORDER:
    builder.add_edge(previous_stage, stage)
    previous_stage = stage
builder.add_edge("asset_management", END)

main_graph = builder.compile()
