"""Key element extraction node."""
from __future__ import annotations

from graphs.nodes.common import load_prompt, model_config_for_stage
from graphs.state import GlobalState, KeyElement
from services.assets import build_keywords
from services.llm import get_llm_service, render_prompt


def extract_elements_node(state: GlobalState) -> dict:
    prompt = load_prompt("extract_elements")
    user_prompt = render_prompt(prompt.user, {"script": state.script})
    raw_items = get_llm_service(model_config_for_stage(state, "extract_elements")).invoke_model(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="elements",
        schema=list[KeyElement],
    )
    elements = []
    for element in raw_items:
        elements.append(
            element.model_copy(
                update={"keywords": list(dict.fromkeys([*element.keywords, *build_keywords(element.name, element.description)]))}
            )
        )
    return {"key_elements": elements}
