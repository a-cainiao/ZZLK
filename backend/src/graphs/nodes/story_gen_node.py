"""Complete story/video content generation node."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.nodes.key_elements import extract_key_elements_from_text
from graphs.nodes.outline_gen_node import _ensure_complete_text
from graphs.state import GlobalState
from services.llm import get_llm_service, render_prompt


def write_story(state: GlobalState) -> str:
    prompt = load_prompt("story_gen")
    outline = (state.outline or state.user_request).strip()
    plan = state.production_plan
    extra_context = "\n".join(
        item
        for item in [
            f"制作方案: {plan.model_dump()}" if plan.model_dump(exclude_defaults=True) else "",
            f"通用视频要求: {'；'.join(state.common_video_requirements)}" if state.common_video_requirements else "",
            feedback_context(state.human_feedback, stage="story_gen"),
        ]
        if item
    )
    user_prompt = render_prompt(prompt.user, {"outline": outline, "user_request": state.user_request})
    if extra_context:
        user_prompt = f"{user_prompt}\n\n补充上下文:\n{extra_context}"

    result = get_llm_service(model_config_for_stage(state, "story_gen")).invoke_raw(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="story",
    )
    story = result.text.strip()
    _ensure_complete_text(story, finish_reason=result.finish_reason, stage_name="story_gen", artifact_name="完整故事/视频内容")

    return story


def story_gen_node(state: GlobalState) -> dict:
    story = write_story(state)
    # Keep element extraction inside this node so the visible workflow remains
    # outline -> story -> storyboard, while downstream image generation still
    # receives role/scene/object anchors.
    with ThreadPoolExecutor(max_workers=1) as executor:
        elements_future = executor.submit(extract_key_elements_from_text, state, story, "story_gen")
        key_elements = elements_future.result()

    return {
        "story": story,
        "key_elements": key_elements,
    }
