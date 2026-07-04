"""Volcengine Ark LLM provider using the official SDK responses API."""
from __future__ import annotations

import json
from typing import Any

from services.llm_providers.base import BaseLLMProvider


class VolcEngineArkLLMProvider(BaseLLMProvider):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._client: Any | None = None

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        if self._client is None:
            from volcenginesdkarkruntime import Ark

            self._client = Ark(
                base_url=self.settings.base_url or "https://ark.cn-beijing.volces.com/api/v3",
                api_key=self.settings.api_key,
            )

        input_messages: list[dict[str, Any]] = []
        if system_prompt:
            input_messages.append(
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": system_prompt}],
                }
            )
        input_messages.append(
            {
                "role": "user",
                "content": [{"type": "input_text", "text": user_prompt}],
            }
        )

        request_kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "input": input_messages,
            "temperature": self.settings.temperature,
            "max_output_tokens": self.settings.max_tokens,
        }
        try:
            response = self._client.responses.create(**request_kwargs)
        except TypeError:
            request_kwargs.pop("temperature", None)
            request_kwargs.pop("max_output_tokens", None)
            response = self._client.responses.create(**request_kwargs)

        return extract_response_text(response)


def extract_response_text(response: Any) -> str:
    output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text:
        return output_text

    data = _to_plain_data(response)
    text_parts = _collect_text_parts(data)
    if text_parts:
        return "\n".join(text_parts).strip()
    if isinstance(data, dict):
        return json.dumps(data, ensure_ascii=False)
    return str(response)


def _to_plain_data(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, dict):
        return {key: _to_plain_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_plain_data(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "__dict__"):
        return {
            key: _to_plain_data(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return value


def _collect_text_parts(value: Any) -> list[str]:
    parts: list[str] = []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        for item in value:
            parts.extend(_collect_text_parts(item))
        return parts
    if not isinstance(value, dict):
        return parts

    for key in ("output_text", "text"):
        item = value.get(key)
        if isinstance(item, str) and item:
            parts.append(item)

    content = value.get("content")
    if isinstance(content, str) and content:
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                item_type = item.get("type")
                item_text = item.get("text") or item.get("content")
                if item_type in {None, "output_text", "text"} and isinstance(item_text, str) and item_text:
                    parts.append(item_text)

    output = value.get("output")
    if isinstance(output, list):
        for item in output:
            parts.extend(_collect_text_parts(item))

    choices = value.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if isinstance(choice, dict):
                parts.extend(_collect_text_parts(choice.get("message")))

    return parts
