"""Video generation and quality retry subgraph."""
from __future__ import annotations

import json
import contextvars
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from loguru import logger
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from graphs.nodes.common import feedback_context, load_prompt, model_dump_list
from graphs.state import HumanFeedback, ProductionPlan, QualityReport, ReferenceImageSet, StageModelConfig, StoryboardScene, VideoSegment
from services.json_utils import parse_json_value
from services.llm import get_llm_service, render_prompt
from services.media import get_media_service
from settings import get_settings


class RetryLoopState(BaseModel):
    storyboard: list[StoryboardScene] = Field(default_factory=list)
    reference_images: list[ReferenceImageSet] = Field(default_factory=list)
    production_plan: ProductionPlan = Field(default_factory=ProductionPlan)
    common_video_requirements: list[str] = Field(default_factory=list)
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    target_scene_indexes: list[int] = Field(default_factory=list)
    video_segments: list[VideoSegment] = Field(default_factory=list)
    quality_report: QualityReport = Field(default_factory=QualityReport)
    retry_count: int = 0
    max_retry: int = 3
    is_quality_passed: bool = False
    stage_model_config: StageModelConfig | None = None


class RetryLoopInput(BaseModel):
    storyboard: list[StoryboardScene]
    reference_images: list[ReferenceImageSet] = Field(default_factory=list)
    production_plan: ProductionPlan = Field(default_factory=ProductionPlan)
    common_video_requirements: list[str] = Field(default_factory=list)
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    target_scene_indexes: list[int] = Field(default_factory=list)
    max_retry: int = 3
    stage_model_config: StageModelConfig | None = None


class RetryLoopOutput(BaseModel):
    video_segments: list[VideoSegment]
    quality_report: QualityReport
    is_quality_passed: bool


def _reference_by_scene(references: list[ReferenceImageSet]) -> dict[int, ReferenceImageSet]:
    return {item.scene_index: item for item in references}


def generate_videos_in_retry_node(state: RetryLoopState) -> dict:
    media = get_media_service(state.stage_model_config)
    settings = get_settings().workflow
    refs = _reference_by_scene(state.reference_images)
    failed = set(state.quality_report.failed_scene_indexes)
    requested = set(state.target_scene_indexes)
    previous_segments = {item.scene_index: item for item in state.video_segments}
    scenes = sorted(state.storyboard, key=lambda item: item.scene_index)
    generation_plan: list[tuple[StoryboardScene, str | None]] = []

    previous_last_frame_url: str | None = None
    for scene in scenes:
        ref = refs.get(scene.scene_index)
        should_regenerate = (
            scene.scene_index not in previous_segments
            or (bool(failed) and scene.scene_index in failed)
            or (bool(requested) and scene.scene_index in requested)
        )

        if should_regenerate:
            first_frame_url = ref.first_frame_url if ref else None
            if settings.parallel_video_workers <= 1:
                first_frame_url = previous_last_frame_url or first_frame_url
            generation_plan.append((scene, first_frame_url))
        else:
            previous_last_frame_url = previous_segments[scene.scene_index].last_frame_url

    logger.info(
        "视频生成计划 scenes={} regenerate={} retry_count={} requested={} failed={} parallel_workers={}",
        len(scenes),
        [scene.scene_index for scene, _ in generation_plan],
        state.retry_count,
        sorted(requested),
        sorted(failed),
        settings.parallel_video_workers,
    )

    def generate_one(scene: StoryboardScene, first_frame_url: str | None) -> VideoSegment:
        ref = refs.get(scene.scene_index)
        reference_urls = ref.reference_urls if ref else []
        requirements = list(dict.fromkeys([*scene.requirements, *state.production_plan.requirements, *state.common_video_requirements]))
        scene_feedback = feedback_context(state.human_feedback, stage="retry_loop", scene_index=scene.scene_index)
        result = media.generate_video(
            scene_index=scene.scene_index,
            description=scene.description,
            duration=scene.duration or settings.default_duration,
            reference_urls=reference_urls,
            first_frame_url=first_frame_url,
            requirements=requirements,
            metadata={
                "production_plan": state.production_plan.model_dump(),
                "human_feedback": scene_feedback,
                "parallel_workers": settings.parallel_video_workers,
            },
        )
        return VideoSegment(
            scene_index=scene.scene_index,
            video_url=result["video_url"],
            description=scene.description,
            duration=scene.duration,
            last_frame_url=result.get("last_frame_url"),
            reference_urls=reference_urls,
            retry_count=state.retry_count,
            generation_metadata={
                "requirements": requirements,
                "human_feedback": scene_feedback,
            },
        )

    generated: dict[int, VideoSegment] = {}
    if generation_plan and settings.parallel_video_workers > 1:
        max_workers = min(settings.parallel_video_workers, len(generation_plan))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(contextvars.copy_context().run, generate_one, scene, first_frame_url): scene.scene_index
                for scene, first_frame_url in generation_plan
            }
            for future in as_completed(futures):
                generated[futures[future]] = future.result()
    else:
        for scene, first_frame_url in generation_plan:
            segment = generate_one(scene, first_frame_url)
            generated[scene.scene_index] = segment
            previous_last_frame_url = segment.last_frame_url

    next_segments = [
        generated.get(scene.scene_index) or previous_segments[scene.scene_index]
        for scene in scenes
        if scene.scene_index in generated or scene.scene_index in previous_segments
    ]
    logger.info("视频生成完成 segments={} generated={}", len(next_segments), sorted(generated.keys()))

    return {"video_segments": next_segments}


def quality_check_in_retry_node(state: RetryLoopState) -> dict:
    settings = get_settings().workflow
    expected = {scene.scene_index for scene in state.storyboard}
    actual = {segment.scene_index for segment in state.video_segments if segment.video_url}
    missing = sorted(expected - actual)

    if missing:
        report = QualityReport(
            overall_score=0.0,
            is_passed=False,
            details=f"缺少视频片段: {missing}",
            failed_scene_indexes=missing,
        )
        logger.warning("质检失败 missing_segments={}", missing)
        return {"quality_report": report, "is_quality_passed": False}

    prompt = load_prompt("quality_check")
    prompt_values = {
        "video_segments": json.dumps(model_dump_list(state.video_segments), ensure_ascii=False),
        "storyboard": json.dumps(model_dump_list(state.storyboard), ensure_ascii=False),
        "min_quality_score": settings.min_quality_score,
    }
    user_prompt = render_prompt(
        prompt.user,
        prompt_values,
    )
    content = get_llm_service(state.stage_model_config).invoke(
        system_prompt=render_prompt(prompt.system, prompt_values),
        user_prompt=user_prompt,
        purpose="quality",
    )
    raw_report: Any = parse_json_value(content, {})
    if not isinstance(raw_report, dict):
        raw_report = {}

    score = float(raw_report.get("overall_score", 0.0))
    failed_scene_indexes = raw_report.get("failed_scene_indexes") or []
    if not isinstance(failed_scene_indexes, list):
        failed_scene_indexes = []

    is_passed = bool(raw_report.get("is_passed", False)) and score >= settings.min_quality_score
    report = QualityReport(
        overall_score=score,
        is_passed=is_passed,
        details=str(raw_report.get("details", "")),
        failed_scene_indexes=[int(item) for item in failed_scene_indexes if str(item).isdigit()],
    )
    logger.info(
        "质检完成 score={} passed={} failed_scene_indexes={}",
        report.overall_score,
        report.is_passed,
        report.failed_scene_indexes,
    )
    return {"quality_report": report, "is_quality_passed": is_passed}


def increment_retry_count(state: RetryLoopState) -> dict:
    logger.info("重试次数递增 next_retry_count={}", state.retry_count + 1)
    return {"retry_count": state.retry_count + 1}


def should_continue_retry(state: RetryLoopState) -> str:
    if state.is_quality_passed:
        logger.info("重试判断 decision=passed retry_count={}", state.retry_count)
        return "passed"
    if state.retry_count < state.max_retry:
        logger.info("重试判断 decision=retry retry_count={} max_retry={}", state.retry_count, state.max_retry)
        return "retry"
    logger.info("重试判断 decision=stop retry_count={} max_retry={}", state.retry_count, state.max_retry)
    return "stop"


def build_retry_loop_subgraph():
    builder = StateGraph(RetryLoopState, input_schema=RetryLoopInput, output_schema=RetryLoopOutput)
    builder.add_node("generate_videos", generate_videos_in_retry_node)
    builder.add_node("quality_check", quality_check_in_retry_node)
    builder.add_node("increment_retry", increment_retry_count)
    builder.set_entry_point("generate_videos")
    builder.add_edge("generate_videos", "quality_check")
    builder.add_conditional_edges(
        "quality_check",
        should_continue_retry,
        {"passed": END, "retry": "increment_retry", "stop": END},
    )
    builder.add_edge("increment_retry", "generate_videos")
    return builder.compile()


retry_loop_subgraph = build_retry_loop_subgraph()
