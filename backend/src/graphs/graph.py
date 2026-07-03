"""Main LangGraph workflow."""
from __future__ import annotations

from langgraph.graph import END, StateGraph

from graphs.loop_graph_retry import retry_loop_subgraph
from graphs.nodes.asset_management_node import asset_management_node
from graphs.nodes.extract_elements_node import extract_elements_node
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.script_gen_node import script_gen_node
from graphs.nodes.storyboard_node import storyboard_node
from graphs.nodes.video_integration_node import video_integration_node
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
    return {
        "max_retry": get_settings().workflow.max_retries,
        "available_assets": available_assets,
        "uploaded_assets": uploaded_assets,
        "stage_status": {
            **state.stage_status,
            "init": StageExecution(stage="script_gen", status="success", message="workflow initialized"),
        },
    }


def call_retry_loop_node(state: GlobalState) -> dict:
    result = retry_loop_subgraph.invoke(
        {
            "storyboard": state.storyboard,
            "reference_images": state.reference_images,
            "production_plan": state.production_plan,
            "common_video_requirements": state.common_video_requirements,
            "human_feedback": state.human_feedback,
            "target_scene_indexes": state.target_scene_indexes,
            "max_retry": state.max_retry,
        }
    )
    return {
        "video_segments": result.get("video_segments", []),
        "quality_report": result.get("quality_report"),
        "is_quality_passed": result.get("is_quality_passed", False),
    }


builder = StateGraph(GlobalState, input_schema=GraphInput, output_schema=GraphOutput)
builder.add_node("init", init_workflow_node)
builder.add_node("script_gen", script_gen_node)
builder.add_node("extract_elements", extract_elements_node)
builder.add_node("storyboard", storyboard_node)
builder.add_node("generate_ref_images", generate_ref_images_node)
builder.add_node("retry_loop", call_retry_loop_node)
builder.add_node("video_integration", video_integration_node)
builder.add_node("asset_management", asset_management_node)

builder.set_entry_point("init")
builder.add_edge("init", "script_gen")
builder.add_edge("script_gen", "extract_elements")
builder.add_edge("extract_elements", "storyboard")
builder.add_edge("storyboard", "generate_ref_images")
builder.add_edge("generate_ref_images", "retry_loop")
builder.add_edge("retry_loop", "video_integration")
builder.add_edge("video_integration", "asset_management")
builder.add_edge("asset_management", END)

main_graph = builder.compile()
