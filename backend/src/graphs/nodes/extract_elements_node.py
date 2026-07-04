"""Key element extraction node."""
from __future__ import annotations

from graphs.nodes.common import load_prompt, model_config_for_stage
from graphs.state import GlobalState, KeyElement
from services.json_utils import parse_json_value
from services.assets import build_keywords
from services.llm import get_llm_service, render_prompt


def extract_elements_node(state: GlobalState) -> dict:
    prompt = load_prompt("extract_elements")
    user_prompt = render_prompt(prompt.user, {"script": state.script})
    content = get_llm_service(model_config_for_stage(state, "extract_elements")).invoke(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="elements",
    )
    raw_items = parse_json_value(content, [])
    elements = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        element = KeyElement.model_validate(item)
        elements.append(
            element.model_copy(
                update={"keywords": list(dict.fromkeys([*element.keywords, *build_keywords(element.name, element.description)]))}
            )
        )
    return {"key_elements": elements}
