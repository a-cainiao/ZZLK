"""Video generation and quality retry subgraph."""
from __future__ import annotations

import json
import contextvars
from concurrent.futures import ThreadPoolExecutor, as_completed

from loguru import logger
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from graphs.nodes.common import feedback_context, load_prompt, model_dump_list
from graphs.state import HumanFeedback, ProductionPlan, QualityReport, ReferenceImageSet, StageModelConfig, StoryboardScene, VideoSegment
from services.llm import get_llm_service, render_prompt
from services.media import get_media_service
from services.media_policy import selected_scene_indexes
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
    video_segments: list[VideoSegment] = Field(default_factory=list)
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
    retry_count: int


def _reference_by_scene(references: list[ReferenceImageSet]) -> dict[int, ReferenceImageSet]:
    return {item.scene_index: item for item in references}


def _compose_seedance_video_prompt(
    *,
    scene: StoryboardScene,
    requirements: list[str],
    production_plan: ProductionPlan,
    common_requirements: list[str],
    scene_feedback: str,
) -> str:
    if scene.seedance_prompt:
        lines = [scene.seedance_prompt, f"输出分辨率：{production_plan.resolution}。"]
        if scene.first_frame_intent:
            lines.append(f"以当前分镜首帧为起点：{scene.first_frame_intent}")
        if scene.motion_between_frames:
            lines.append(f"连续动作：{scene.motion_between_frames}")
        if scene.last_frame_intent:
            lines.append(f"以当前分镜尾帧状态为终点：{scene.last_frame_intent}")
        if requirements:
            lines.append(f"生成要求：{'；'.join(requirements)}")
        if scene_feedback:
            lines.append(f"人工反馈：{scene_feedback}")
        lines.append("纯净画面，无字幕、无水印、无二维码、无电话、无乱码文字；人物手指自然，主体身份、服装、场景和参考图保持一致。")
        return "\n".join(line for line in lines if line)

    base_visual = scene.ai_visual_prompt or scene.description
    lines = [
        f"生成一个{scene.duration or get_settings().workflow.default_duration}秒视频镜头。",
        f"视频品类：{scene.content_type or production_plan.content_type or production_plan.metadata.get('content_type', 'auto')}",
        f"镜头功能：{scene.shot_function or '叙事/信息推进'}",
        f"画面主体与环境：{base_visual}",
        f"单一动作：{scene.visual_action or base_visual}",
        f"首帧状态：{scene.first_frame_intent or base_visual}",
        f"尾帧状态：{scene.last_frame_intent or scene.visual_action or base_visual}",
        f"中间运动：{scene.motion_between_frames or scene.visual_action or '自然、稳定、连续的轻微运动'}",
        f"景别与构图：{scene.shot_type}，{production_plan.video_ratio or '9:16'}构图，主体居中，头部和关键物体不要贴边。",
        f"输出分辨率：{production_plan.resolution}。",
        f"运镜：{scene.camera_movement or '自然稳定'}。",
    ]
    if production_plan.style:
        lines.append(f"整体风格：{production_plan.style}。")
    if scene.dialogue_or_voiceover:
        lines.append(f"台词/旁白参考：{scene.dialogue_or_voiceover}")
    if scene.sfx:
        lines.append(f"声音氛围：{scene.sfx}")
    if scene.caption:
        lines.append(f"字幕与卖点仅供后期叠加，不要生成在画面中：{scene.caption}")
    if requirements:
        lines.append(f"生成要求：{'；'.join(requirements)}")
    if common_requirements:
        lines.append(f"通用约束：{'；'.join(common_requirements)}")
    if production_plan.negative_prompts:
        lines.append(f"避免：{'；'.join(production_plan.negative_prompts)}")
    if scene_feedback:
        lines.append(f"人工反馈：{scene_feedback}")
    lines.append("纯净画面，无字幕、无水印、无二维码、无电话、无乱码文字；人物手指自然，主体身份、服装、场景和参考图保持一致。")
    lines.append("如请求中包含参考图片，请按图片1、图片2的顺序理解素材，不要使用文件名或素材ID来指代画面内容。")
    return "\n".join(line for line in lines if line)


def generate_videos_in_retry_node(state: RetryLoopState) -> dict:
    settings = get_settings().workflow
    refs = _reference_by_scene(state.reference_images)
    failed = set(state.quality_report.failed_scene_indexes)
    requested = selected_scene_indexes([scene.scene_index for scene in state.storyboard], state.target_scene_indexes)
    previous_segments = {item.scene_index: item for item in state.video_segments}
    scenes = sorted(state.storyboard, key=lambda item: item.scene_index)
    if state.retry_count:
        to_generate = requested & failed
    elif state.target_scene_indexes:
        to_generate = requested
    else:
        to_generate = requested - {index for index, item in previous_segments.items() if item.video_url}
    generation_plan = [scene for scene in scenes if scene.scene_index in to_generate]
    media = get_media_service(state.stage_model_config, planned_videos=len(generation_plan))

    logger.info(
        "视频生成计划 scenes={} regenerate={} retry_count={} requested={} failed={} parallel_workers={}",
        len(scenes),
        [scene.scene_index for scene in generation_plan],
        state.retry_count,
        sorted(requested),
        sorted(failed),
        settings.parallel_video_workers,
    )

    def generate_one(scene: StoryboardScene, previous_last_frame_url: str | None = None) -> VideoSegment:
        ref = refs.get(scene.scene_index)
        reference_urls = ref.reference_urls if ref else []
        first_frame_url = (ref.first_frame_url if ref else None) or previous_last_frame_url
        last_frame_url = ref.last_frame_url if ref else None
        requirements = list(dict.fromkeys([*scene.requirements, *state.production_plan.requirements, *state.common_video_requirements]))
        scene_feedback = feedback_context(state.human_feedback, stage="retry_loop", scene_index=scene.scene_index)
        video_description = _compose_seedance_video_prompt(
            scene=scene,
            requirements=requirements,
            production_plan=state.production_plan,
            common_requirements=state.common_video_requirements,
            scene_feedback=scene_feedback,
        )
        result = media.generate_video(
            scene_index=scene.scene_index,
            description=video_description,
            duration=scene.duration or settings.default_duration,
            reference_urls=reference_urls,
            first_frame_url=first_frame_url,
            last_frame_url=last_frame_url,
            requirements=requirements,
            metadata={
                "production_plan": state.production_plan.model_dump(),
                "storyboard_scene": scene.model_dump(),
                "human_feedback": scene_feedback,
                "parallel_workers": settings.parallel_video_workers,
            },
        )
        return VideoSegment(
            scene_index=scene.scene_index,
            video_url=result["video_url"],
            description=video_description,
            duration=scene.duration,
            last_frame_url=result.get("last_frame_url"),
            reference_urls=reference_urls,
            retry_count=state.retry_count,
            generation_metadata={
                **result.get("video_usage", {}),
                "task_id": result.get("task_id"),
                "first_frame_url": first_frame_url,
                "last_frame_url": last_frame_url,
                "requirements": requirements,
                "human_feedback": scene_feedback,
            },
        )

    generated: dict[int, VideoSegment] = {}
    if generation_plan and settings.parallel_video_workers > 1:
        max_workers = min(settings.parallel_video_workers, len(generation_plan))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(contextvars.copy_context().run, generate_one, scene): scene.scene_index
                for scene in generation_plan
            }
            for future in as_completed(futures):
                generated[futures[future]] = future.result()
    else:
        previous_last_frame_url = None
        for scene in scenes:
            if scene.scene_index in to_generate:
                segment = generate_one(scene, previous_last_frame_url)
                generated[scene.scene_index] = segment
            else:
                segment = previous_segments.get(scene.scene_index)
            previous_last_frame_url = segment.last_frame_url if segment else None

    next_segments = [
        generated.get(scene.scene_index) or previous_segments[scene.scene_index]
        for scene in scenes
        if scene.scene_index in generated or scene.scene_index in previous_segments
    ]
    logger.info("视频生成完成 segments={} generated={}", len(next_segments), sorted(generated.keys()))

    return {"video_segments": next_segments}


def quality_check_in_retry_node(state: RetryLoopState) -> dict:
    settings = get_settings().workflow
    expected = selected_scene_indexes([scene.scene_index for scene in state.storyboard], state.target_scene_indexes)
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
        "video_segments": json.dumps(
            model_dump_list([item for item in state.video_segments if item.scene_index in expected]), ensure_ascii=False
        ),
        "storyboard": json.dumps(
            model_dump_list([item for item in state.storyboard if item.scene_index in expected]), ensure_ascii=False
        ),
        "min_quality_score": settings.min_quality_score,
    }
    user_prompt = render_prompt(
        prompt.user,
        prompt_values,
    )
    raw_report = get_llm_service(state.stage_model_config).invoke_model(
        system_prompt=render_prompt(prompt.system, prompt_values),
        user_prompt=user_prompt,
        purpose="quality",
        schema=QualityReport,
    )

    score = float(raw_report.overall_score)
    failed_scene_indexes = sorted(expected.intersection(raw_report.failed_scene_indexes))

    is_passed = bool(raw_report.is_passed) and score >= settings.min_quality_score and not raw_report.failed_scene_indexes
    report = QualityReport(
        overall_score=score,
        is_passed=is_passed,
        details=raw_report.details,
        failed_scene_indexes=failed_scene_indexes,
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
    if state.quality_report.failed_scene_indexes and state.retry_count < state.max_retry:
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
