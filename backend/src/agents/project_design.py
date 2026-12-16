"""Resolve the creative brief before any shot scopes or media budgets are frozen."""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.auto_brief import resolve_brief
from graphs.nodes.common import load_prompt
from graphs.studio import AudioMode, Settings
from services.llm import get_llm_service, render_prompt
from services.shot_design import MAX_SHOTS


class DesignFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    duration_seconds: int | None = Field(default=None, strict=True, ge=1, le=1800)
    scene_count: int | None = Field(default=None, strict=True, ge=1, le=MAX_SHOTS)
    ratio: Literal["9:16", "16:9", "1:1"] | None = None
    style: str | None = Field(default=None, max_length=400)
    audience: str | None = Field(default=None, max_length=200)
    audio_mode: AudioMode | None = None


class DesignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    user_request: str = Field(min_length=1, max_length=4000)
    requirements: str = Field(default="", max_length=2000)
    overrides: DesignFields = Field(default_factory=DesignFields)
    suggestion: DesignFields | None = None
    use_llm: bool = Field(default=False, strict=True)


def design_parameters(request: DesignRequest) -> dict:
    overrides = request.overrides.model_dump(exclude_none=True)
    suggestion = request.suggestion.model_dump(exclude_none=True) if request.suggestion else {}
    result = resolve_brief(request.user_request, request.requirements, overrides, suggestion)
    if request.use_llm and "local" in result["sources"].values():
        prompt = load_prompt("project_design")
        fixed = {k: v for k, v in result["values"].items() if result["sources"][k] in ("text", "manual")}
        data = {"topic": request.user_request, "requirements": request.requirements, "fixed": fixed}
        suggestion = get_llm_service().invoke_model(
            system_prompt=prompt.system,
            user_prompt=render_prompt(prompt.user, {"brief": json.dumps(data, ensure_ascii=False)}),
            purpose="project_design", schema=DesignFields,
        ).model_dump(exclude_none=True)
        result = resolve_brief(request.user_request, request.requirements, overrides, suggestion)
    Settings(user_request=request.user_request, requirements=request.requirements, **result["values"])
    return {**result, "suggestion": suggestion}
