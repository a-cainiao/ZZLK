"""Key role, scene, and object extraction helpers."""
from __future__ import annotations

from graphs.nodes.common import load_prompt, model_config_for_stage
from graphs.state import GlobalState, KeyElement
from services.assets import build_keywords
from services.llm import get_llm_service, render_prompt


def extract_key_elements_from_text(state: GlobalState, story: str, stage: str = "story_gen",
                                   *, locked_assets: list[str] | None = None) -> list[KeyElement]:
    prompt = load_prompt("key_elements")
    user_prompt = render_prompt(prompt.user, {"story": story, "locked_assets": locked_assets})
    raw_items = get_llm_service(model_config_for_stage(state, stage)).invoke_model(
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
    return elements
