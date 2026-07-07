"""OpenAI-compatible chat-completions provider."""
from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from services.llm_providers.base import BaseLLMProvider
from services.json_utils import extract_finish_reason, extract_response_text, extract_usage, to_plain_data
from services.llm_types import LLMProviderError, LLMRawResult


class OpenAICompatibleLLMProvider(BaseLLMProvider):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._client: Any | None = None

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        try:
            result = self._invoke_langchain(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose)
            if result.text:
                return result
        except Exception:
            result = None

        fallback = self._invoke_openai_sdk(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose)
        if fallback.text:
            return fallback
        raise LLMProviderError(
            provider=self.settings.provider,
            model=self.settings.model,
            purpose=purpose,
            message="empty response content from LangChain and OpenAI SDK fallback",
        )

    def _invoke_langchain(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        if self._client is None:
            from langchain_openai import ChatOpenAI

            client_kwargs: dict[str, Any] = {
                "model": self.settings.model,
                "api_key": self.settings.api_key,
                "base_url": self.settings.base_url,
                "temperature": self.settings.temperature,
            }
            if self.settings.max_tokens is not None:
                client_kwargs["max_tokens"] = self.settings.max_tokens
            self._client = ChatOpenAI(**client_kwargs)

        response = self._client.invoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        raw = to_plain_data(response)
        text = extract_response_text(raw)
        return LLMRawResult(
            text=text,
            raw=raw,
            provider=self.settings.provider,
            model=self.settings.model,
            usage=extract_usage(raw),
            finish_reason=extract_finish_reason(raw),
            metadata={"purpose": purpose, "client": "langchain"},
        )

    def _invoke_openai_sdk(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        from openai import OpenAI

        client = OpenAI(
            api_key=self.settings.api_key,
            base_url=self.settings.base_url,
        )
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        request_kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "messages": messages,
            "temperature": self.settings.temperature,
        }
        if self.settings.max_tokens is not None:
            request_kwargs["max_tokens"] = self.settings.max_tokens

        response = client.chat.completions.create(**request_kwargs)
        raw = to_plain_data(response)
        text = extract_response_text(raw)
        return LLMRawResult(
            text=text,
            raw=raw,
            provider=self.settings.provider,
            model=self.settings.model,
            usage=extract_usage(raw),
            finish_reason=extract_finish_reason(raw),
            metadata={"purpose": purpose, "client": "openai-sdk-fallback"},
        )
