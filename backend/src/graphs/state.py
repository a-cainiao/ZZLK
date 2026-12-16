"""Workflow state and public schemas."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


StageName = Literal[
    "init",
    "outline_gen",
    "story_gen",
    "storyboard",
    "generate_ref_images",
    "retry_loop",
    "video_integration",
    "asset_management",
]


class ProductionPlan(BaseModel):
    title: str = ""
    style: str = ""
    content_type: str = ""
    target_platform: str = "douyin"
    audience: str = ""
    objective: str = ""
    duration_seconds: int | None = Field(default=None, ge=1)
    video_ratio: str = "9:16"
    resolution: str = "480p"
    language: str = "zh-CN"
    requirements: list[str] = Field(default_factory=list)
    negative_prompts: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AssetItem(BaseModel):
    asset_id: str
    name: str
    type: Literal["role", "supporting_role", "scene", "object", "style", "audio", "video", "other"] = "other"
    path: str = ""
    url: str = ""
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    fixed: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class AssetMatch(BaseModel):
    asset_id: str
    name: str
    type: str = "other"
    url: str = ""
    path: str = ""
    score: float = Field(default=0.0, ge=0.0)
    matched_keywords: list[str] = Field(default_factory=list)


class HumanFeedback(BaseModel):
    stage: StageName
    instruction: str
    scene_indexes: list[int] = Field(default_factory=list)
    attachments: list[AssetItem] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class StageModelConfig(BaseModel):
    provider: Literal["mock", "openai", "dashscope", "volcengine", "kimi"] | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    image_model: str | None = None
    video_model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class StageExecution(BaseModel):
    stage: StageName
    status: Literal["pending", "running", "success", "failed", "waiting_feedback", "skipped"] = "pending"
    message: str = ""
    retry_count: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class KeyElement(BaseModel):
    type: Literal["role", "scene", "object"] = "scene"
    name: str
    description: str = ""
    aliases: list[str] = Field(default_factory=list, max_length=12)
    keywords: list[str] = Field(default_factory=list)


class StoryboardScene(BaseModel):
    scene_index: int = Field(..., ge=1)
    element_ids: list[str] | None = Field(default=None, max_length=100)
    frame_recommendation: Literal["", "first_frame_only", "first_last_frame"] = ""
    frame_reason: str = Field(default="", max_length=300)
    content_type: str = ""
    shot_function: str = ""
    title: str = ""
    scene: str = ""
    description: str = ""
    duration: int = Field(default=5, ge=1, le=60)
    shot_type: str = "中景"
    camera_movement: str = "静止"
    visual_action: str = ""
    ai_visual_prompt: str = ""
    first_frame_intent: str = ""
    last_frame_intent: str = ""
    motion_between_frames: str = ""
    seedance_prompt: str = ""
    dialogue_or_voiceover: str = ""
    sfx: str = ""
    caption: str = ""
    post_production_notes: str = ""
    editing_note: str = ""
    requirements: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def fill_compatible_fields(self) -> "StoryboardScene":
        # Partial revisions use exclude_unset. Compatibility defaults are not
        # model-authored edits, even though assigning them marks them as set.
        implicit = {"description", "visual_action", "ai_visual_prompt"} - self.model_fields_set
        if not self.description:
            self.description = "；".join(
                item
                for item in [
                    self.title,
                    self.scene,
                    self.visual_action,
                    self.ai_visual_prompt,
                ]
                if item
            )
        if not self.ai_visual_prompt and self.description:
            self.ai_visual_prompt = self.description
        if not self.visual_action and self.description:
            self.visual_action = self.description
        self.model_fields_set.difference_update(implicit)
        return self


class ReferenceImageSet(BaseModel):
    scene_index: int
    description: str = ""
    first_frame_url: str | None = None
    last_frame_url: str | None = None
    first_frame_local_path: str = ""
    last_frame_local_path: str = ""
    reference_urls: list[str] = Field(default_factory=list)
    matched_elements: list[str] = Field(default_factory=list)
    matched_assets: list[AssetMatch] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    generation_metadata: dict[str, Any] = Field(default_factory=dict)


class VideoSegment(BaseModel):
    scene_index: int
    video_url: str
    description: str
    duration: int = 5
    last_frame_url: str | None = None
    reference_urls: list[str] = Field(default_factory=list)
    retry_count: int = 0
    generation_metadata: dict[str, Any] = Field(default_factory=dict)


class QualityReport(BaseModel):
    overall_score: float = Field(default=0.0, ge=0.0, le=1.0)
    is_passed: bool = False
    details: str = ""
    failed_scene_indexes: list[int] = Field(default_factory=list)


class GlobalState(BaseModel):
    user_request: str
    production_plan: ProductionPlan = Field(default_factory=ProductionPlan)
    common_video_requirements: list[str] = Field(default_factory=list)
    asset_library_path: str = ""
    uploaded_assets: list[AssetItem] = Field(default_factory=list)
    available_assets: list[AssetItem] = Field(default_factory=list)
    bound_references: dict[int, list[dict]] = Field(default_factory=dict)
    bound_elements: dict[int, list[dict]] = Field(default_factory=dict)
    retained_first_frames: dict[int, str] = Field(default_factory=dict)
    human_feedback: list[HumanFeedback] = Field(default_factory=list)
    model_configs: dict[StageName, StageModelConfig] = Field(default_factory=dict)
    target_scene_indexes: list[int] = Field(default_factory=list)
    resume_from_stage: StageName | None = None
    stage_status: dict[str, StageExecution] = Field(default_factory=dict)
    outline: str = ""
    story: str = ""
    key_elements: list[KeyElement] = Field(default_factory=list)
    storyboard: list[StoryboardScene] = Field(default_factory=list)
    reference_images: list[ReferenceImageSet] = Field(default_factory=list)
    video_segments: list[VideoSegment] = Field(default_factory=list)
    quality_report: QualityReport = Field(default_factory=QualityReport)
    final_video_url: str = ""
    asset_library: dict = Field(default_factory=dict)
    retry_count: int = 0
    max_retry: int = 3
    is_quality_passed: bool = False


class GraphInput(BaseModel):
    user_request: str = Field(..., description="用户输入的视频创作需求")
    production_plan: ProductionPlan = Field(default_factory=ProductionPlan, description="用户指定制作方案")
    common_video_requirements: list[str] = Field(default_factory=list, description="竖屏视频通用要求")
    asset_library_path: str = Field(default="", description="本地素材库目录或 manifest 路径")
    uploaded_assets: list[AssetItem] = Field(default_factory=list, description="手动上传或注册的素材")
    human_feedback: list[HumanFeedback] = Field(default_factory=list, description="人类反馈式阶段指令")
    model_configs: dict[StageName, StageModelConfig] = Field(default_factory=dict, description="按节点覆盖模型配置")
    resume_from_stage: StageName | None = Field(default=None, description="用于阶段重跑的起始节点")
    target_scene_indexes: list[int] = Field(default_factory=list, description="阶段重跑时限定处理的分镜")


class GraphOutput(BaseModel):
    outline: str = ""
    story: str = ""
    key_elements: list[KeyElement] = Field(default_factory=list)
    storyboard: list[StoryboardScene] = Field(default_factory=list)
    reference_images: list[ReferenceImageSet] = Field(default_factory=list)
    video_segments: list[VideoSegment] = Field(default_factory=list)
    final_video_url: str
    quality_report: QualityReport
    asset_library: dict = Field(default_factory=dict)
    stage_status: dict[str, StageExecution] = Field(default_factory=dict)
