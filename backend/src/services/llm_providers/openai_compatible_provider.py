"""OpenAI-compatible chat-completions provider."""
from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from services.llm_providers.base import BaseLLMProvider


class OpenAICompatibleLLMProvider(BaseLLMProvider):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._client: Any | None = None

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        if self._client is None:
            from langchain_openai import ChatOpenAI

            self._client = ChatOpenAI(
                model=self.settings.model,
                api_key=self.settings.api_key,
                base_url=self.settings.base_url,
                temperature=self.settings.temperature,
                max_tokens=self.settings.max_tokens,
            )

        response = self._client.invoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt),
            ]
        )
        content = response.content
        if isinstance(content, str):
            return content
        return json.dumps(content, ensure_ascii=False)
