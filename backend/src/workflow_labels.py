"""Human-readable labels for workflow stages and LLM purposes."""
from __future__ import annotations


STAGE_LABELS: dict[str, str] = {
    "init": "初始化",
    "outline_gen": "大纲生成",
    "story_gen": "完整故事生成",
    "storyboard": "分镜脚本",
    "generate_ref_images": "参考图生成",
    "retry_loop": "视频生成与质检",
    "video_integration": "视频整合",
    "asset_management": "素材库归档",
}

PURPOSE_LABELS: dict[str, str] = {
    "director": "导演规划",
    "studio_brief": "创意策划",
    "project_design": "项目参数规划",
    "studio_review": "分镜复核",
    "studio_revise": "局部修订分镜",
    "outline": "大纲生成",
    "story": "完整故事生成",
    "elements": "关键元素提取",
    "storyboard": "分镜脚本",
    "quality": "视频质量检查",
}


def stage_label(stage: str) -> str:
    """Return a Chinese label while keeping unknown stages visible in logs."""
    return STAGE_LABELS.get(stage, stage)


def purpose_label(purpose: str) -> str:
    """Return a Chinese label for an LLM invocation purpose."""
    return PURPOSE_LABELS.get(purpose, purpose)
