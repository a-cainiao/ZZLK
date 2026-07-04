"""Shared node helpers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from graphs.state import GlobalState, StageModelConfig, StageName
from settings import BACKEND_ROOT


@dataclass(frozen=True)
class PromptSpec:
    name: str
    sections: dict[str, str]

    @property
    def system(self) -> str:
        return self.sections.get("system", "")

    @property
    def user(self) -> str:
        return self.sections.get("user", "")

    def section(self, name: str) -> str:
        return self.sections.get(_normalize_section_name(name), "")


def _normalize_section_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def load_prompt(name: str) -> PromptSpec:
    path = BACKEND_ROOT / "prompts" / f"{name}.md"
    text = path.read_text(encoding="utf-8")
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", text, re.MULTILINE))
    sections: dict[str, str] = {}

    for index, match in enumerate(matches):
        section_name = _normalize_section_name(match.group(1))
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[section_name] = text[start:end].strip()

    return PromptSpec(name=name, sections=sections)


def model_dump_list(items: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in items:
        if hasattr(item, "model_dump"):
            result.append(item.model_dump())
        elif isinstance(item, dict):
            result.append(item)
    return result


def model_config_for_stage(state: GlobalState, stage: StageName) -> StageModelConfig | None:
    return state.model_configs.get(stage)


def feedback_context(items: list[Any], *, stage: str, scene_index: int | None = None) -> str:
    lines: list[str] = []
    for item in items:
        item_stage = getattr(item, "stage", None)
        if item_stage != stage:
            continue
        scene_indexes = getattr(item, "scene_indexes", []) or []
        if scene_index is not None and scene_indexes and scene_index not in scene_indexes:
            continue
        instruction = getattr(item, "instruction", "")
        if instruction:
            lines.append(str(instruction))
    return "\n".join(lines)
