"""Storyboard planning node."""
from __future__ import annotations

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState, StoryboardScene
from services.json_utils import parse_json_value
from services.llm import get_llm_service, render_prompt


def storyboard_node(state: GlobalState) -> dict:
    prompt = load_prompt("storyboard")
    plan = state.production_plan
    user_prompt = render_prompt(prompt.user, {"script": state.script})
    extra_context = "\n".join(
        item
        for item in [
            f"目标平台: {plan.target_platform}",
            f"画幅: {plan.video_ratio}",
            f"分辨率: {plan.resolution}",
            f"制作要求: {'；'.join(plan.requirements + state.common_video_requirements)}",
            feedback_context(state.human_feedback, stage="storyboard"),
        ]
        if item
    )
    if extra_context:
        user_prompt = f"{user_prompt}\n\n补充上下文:\n{extra_context}"
    content = get_llm_service(model_config_for_stage(state, "storyboard")).invoke(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="storyboard",
    )
    raw_items = parse_json_value(content, [])
    scenes = [StoryboardScene.model_validate(item) for item in raw_items if isinstance(item, dict)]
    if not scenes:
        scenes = [StoryboardScene(scene_index=1, description=state.script[:200] or state.user_request)]
    requirements = plan.requirements + state.common_video_requirements
    if requirements:
        scenes = [
            scene.model_copy(update={"requirements": list(dict.fromkeys([*scene.requirements, *requirements]))})
            for scene in scenes
        ]
    return {"storyboard": scenes}
