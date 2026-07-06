"""Script generation node."""
from __future__ import annotations

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState
from services.llm import get_llm_service, render_prompt


def script_gen_node(state: GlobalState) -> dict:
    prompt = load_prompt("script_gen")
    plan = state.production_plan
    extra_context = "\n".join(
        item
        for item in [
            f"制作方案: {plan.model_dump()}" if plan.model_dump(exclude_defaults=True) else "",
            f"通用视频要求: {'；'.join(state.common_video_requirements)}" if state.common_video_requirements else "",
            feedback_context(state.human_feedback, stage="script_gen"),
        ]
        if item
    )
    user_prompt = render_prompt(prompt.user, {"user_request": state.user_request})
    if extra_context:
        user_prompt = f"{user_prompt}\n\n补充上下文:\n{extra_context}"
    script = get_llm_service(model_config_for_stage(state, "script_gen")).invoke_text(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="script",
    )
    return {"script": script.strip()}
