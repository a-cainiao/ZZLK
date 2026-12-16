"""Workflow stage registry and execution helpers."""
from __future__ import annotations

from collections.abc import Callable
from time import perf_counter
from typing import Any

from loguru import logger

from graphs.loop_graph_retry import retry_loop_subgraph
from graphs.nodes.asset_management_node import asset_management_node
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.outline_gen_node import outline_gen_node
from graphs.nodes.story_gen_node import story_gen_node
from graphs.nodes.storyboard_node import storyboard_node
from graphs.nodes.video_integration_node import video_integration_node
from graphs.state import GlobalState, StageExecution, StageName
from services.media_policy import current_media_session, media_session
from settings import get_settings
from workflow_labels import stage_label


StageNode = Callable[[GlobalState], dict[str, Any]]


class StageExecutionError(RuntimeError):
    def __init__(self, *, execution: StageExecution, stage_status: dict[str, StageExecution]) -> None:
        self.execution = execution
        self.stage_status = stage_status
        super().__init__(execution.message)


WORKFLOW_STAGE_ORDER: list[StageName] = [
    "outline_gen",
    "story_gen",
    "storyboard",
    "generate_ref_images",
    "retry_loop",
    "video_integration",
    "asset_management",
]


def call_retry_loop_node(state: GlobalState) -> dict[str, Any]:
    session = current_media_session()
    frame_mode = session.frame_mode if session else get_settings().image.reference_frame_mode
    # All rounds share one allowance, including the initial pass and concurrent retries.
    with media_session(mock=False, frame_mode=frame_mode):
        result = retry_loop_subgraph.invoke(
            {
                "storyboard": state.storyboard,
                "reference_images": state.reference_images,
                "video_segments": state.video_segments,
                "production_plan": state.production_plan,
                "common_video_requirements": state.common_video_requirements,
                "human_feedback": state.human_feedback,
                "target_scene_indexes": state.target_scene_indexes,
                "max_retry": state.max_retry,
                "stage_model_config": state.model_configs.get("retry_loop"),
            }
        )
    return {
        "video_segments": result.get("video_segments", []),
        "quality_report": result.get("quality_report"),
        "is_quality_passed": result.get("is_quality_passed", False),
        "retry_count": result.get("retry_count", 0),
        "final_video_url": "",
    }


STAGE_NODE_MAP: dict[StageName, StageNode] = {
    "outline_gen": outline_gen_node,
    "story_gen": story_gen_node,
    "storyboard": storyboard_node,
    "generate_ref_images": generate_ref_images_node,
    "retry_loop": call_retry_loop_node,
    "video_integration": video_integration_node,
    "asset_management": asset_management_node,
}


def run_stage_node(stage: StageName, node: StageNode, state: GlobalState) -> dict[str, Any]:
    started_at = perf_counter()
    label = stage_label(stage)
    logger.info("阶段开始 stage={} stage_name={}", stage, label)
    try:
        update = node(state)
        duration_ms = round((perf_counter() - started_at) * 1000, 2)
        logger.info(
            "阶段完成 stage={} stage_name={} duration_ms={} update_keys={}",
            stage,
            label,
            duration_ms,
            ",".join(update.keys()),
        )
        return {
            **update,
            "stage_status": {
                **state.stage_status,
                stage: StageExecution(
                    stage=stage,
                    status="success",
                    message=f"{label}已完成",
                    retry_count=update.get("retry_count", state.retry_count),
                    metadata={"duration_ms": duration_ms},
                ),
            },
        }
    except Exception as exc:
        duration_ms = round((perf_counter() - started_at) * 1000, 2)
        logger.exception("阶段失败 stage={} stage_name={} duration_ms={}", stage, label, duration_ms)
        execution = StageExecution(
            stage=stage,
            status="failed",
            message=str(exc) or exc.__class__.__name__,
            retry_count=state.retry_count,
            metadata={"duration_ms": duration_ms, "error_type": exc.__class__.__name__},
        )
        raise StageExecutionError(
            execution=execution,
            stage_status={**state.stage_status, stage: execution},
        ) from exc


def build_registered_stage_node(stage: StageName) -> StageNode:
    node = STAGE_NODE_MAP[stage]

    def wrapped(state: GlobalState) -> dict[str, Any]:
        return run_stage_node(stage, node, state)

    wrapped.__name__ = f"{stage}_registered_node"
    return wrapped
