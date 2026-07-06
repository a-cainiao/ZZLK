"""Shared LLM service types and errors."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LLMRawResult(BaseModel):
    text: str = ""
    raw: Any | None = None
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    finish_reason: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class LLMProviderError(RuntimeError):
    def __init__(self, *, provider: str, model: str, purpose: str, message: str) -> None:
        self.provider = provider
        self.model = model
        self.purpose = purpose
        super().__init__(f"LLM provider failed provider={provider} model={model} purpose={purpose}: {message}")


class LLMStructuredParseError(ValueError):
    def __init__(
        self,
        *,
        provider: str,
        model: str,
        purpose: str,
        message: str,
        schema_name: str | None = None,
        raw_text: str = "",
    ) -> None:
        self.provider = provider
        self.model = model
        self.purpose = purpose
        self.schema_name = schema_name
        self.raw_text = raw_text
        preview = raw_text.replace("\r", " ").replace("\n", " ")[:500]
        schema_part = f" schema={schema_name}" if schema_name else ""
        preview_part = f" raw_preview={preview!r}" if preview else ""
        super().__init__(
            f"LLM structured output parse failed provider={provider} model={model} "
            f"purpose={purpose}{schema_part}: {message}{preview_part}"
        )
