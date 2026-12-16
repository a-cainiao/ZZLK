"""Volcengine Ark LLM provider using the official SDK responses API."""
from __future__ import annotations

import json
from typing import Any

from services.llm_providers.base import BaseLLMProvider
from services.json_utils import extract_finish_reason, extract_response_text, extract_usage, to_plain_data
from services.llm_types import LLMProviderError, LLMRawResult


def _load_ark_client_class() -> type[Any]:
    try:
        from volcenginesdkarkruntime import Ark

        return Ark
    except ImportError:
        from volcenginesdkarkruntime._client import Ark

        return Ark


class VolcEngineArkLLMProvider(BaseLLMProvider):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._client: Any | None = None

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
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
        }
        if self.settings.max_tokens is not None:
            request_kwargs["max_output_tokens"] = self.settings.max_tokens
        base = self.settings.base_url or "https://ark.cn-beijing.volces.com/api/v3"
        if self._client is None:
            try:
                Ark = _load_ark_client_class()
            except ImportError:
                Ark = None
            if Ark is not None:
                self._client = Ark(base_url=base, api_key=self.settings.api_key)
        if self._client is None:
            # Choose the transport before submission. Never retry an uncertain SDK request over HTTP.
            import requests

            try:
                result = requests.post(
                    base.rstrip("/") + "/responses", json=request_kwargs, timeout=(10, 180),
                    headers={"Authorization": "Bearer " + str(self.settings.api_key)}, allow_redirects=False,
                )
                if result.status_code != 200:
                    raise LLMProviderError(provider="volcengine", model=self.settings.model, purpose=purpose,
                                           message=f"HTTP {result.status_code}")
                response = result.json()
            except (requests.RequestException, ValueError):
                raise LLMProviderError(provider="volcengine", model=self.settings.model, purpose=purpose,
                                       message="invalid response or network error") from None
        else:
            try:
                response = self._client.responses.create(**request_kwargs)
            except TypeError:
                request_kwargs.pop("temperature", None)
                request_kwargs.pop("max_output_tokens", None)
                response = self._client.responses.create(**request_kwargs)

        raw = to_plain_data(response)
        text = extract_response_text(raw)
        if not text and isinstance(raw, dict):
            text = json.dumps(raw, ensure_ascii=False)
        return LLMRawResult(
            text=text,
            raw=raw,
            provider=self.settings.provider,
            model=self.settings.model,
            usage=extract_usage(raw),
            finish_reason=extract_finish_reason(raw),
            metadata={"purpose": purpose, "client": "volcengine-ark-sdk" if self._client else "ark-http"},
        )
