"""Storyboard planning node."""
from __future__ import annotations

import json

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState, StoryboardScene
from services.llm import get_llm_service, render_prompt
from services.llm_types import LLMStructuredParseError
from services.shot_design import element_catalog


def storyboard_node(state: GlobalState) -> dict:
    prompt = load_prompt("storyboard")
    plan = state.production_plan
    story_text = state.story
    user_prompt = render_prompt(prompt.user, {
        "story": story_text, "user_request": state.user_request,
        "key_elements": json.dumps(element_catalog(state.key_elements), ensure_ascii=False),
    })
    extra_context = "\n".join(
        item
        for item in [
            f"目标平台: {plan.target_platform}",
            f"用户指定视频品类: {plan.content_type or plan.metadata.get('content_type', '')}",
            f"画幅: {plan.video_ratio}",
            f"分辨率: {plan.resolution}",
            f"制作要求: {'；'.join(plan.requirements + state.common_video_requirements)}",
            feedback_context(state.human_feedback, stage="storyboard"),
        ]
        if item
    )
    if extra_context:
        user_prompt = f"{user_prompt}\n\n补充上下文:\n{extra_context}"
    model_config = model_config_for_stage(state, "storyboard")
    service = get_llm_service(model_config)
    scenes = service.invoke_model(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="storyboard",
        schema=list[StoryboardScene],
    )
    if not scenes:
        if service.settings.provider == "mock":
            scenes = [StoryboardScene(scene_index=1, description=story_text[:200] or state.user_request)]
        else:
            raise LLMStructuredParseError(
                provider=service.settings.provider,
                model=service.settings.model,
                purpose="storyboard",
                schema_name="list[StoryboardScene]",
                message="storyboard must contain at least one scene",
                raw_text="[]",
            )
    plan_content_type = plan.content_type or str(plan.metadata.get("content_type", "") or "")
    requirements = plan.requirements + state.common_video_requirements
    if requirements:
        scenes = [
            scene.model_copy(update={"requirements": list(dict.fromkeys([*scene.requirements, *requirements]))})
            for scene in scenes
        ]
    scenes = [
        scene.model_copy(update={"content_type": scene.content_type or plan_content_type or "other"})
        for scene in scenes
    ]
    return {"storyboard": scenes}
