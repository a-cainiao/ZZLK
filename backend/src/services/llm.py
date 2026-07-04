"""Unified LLM adapter entrypoint."""
from __future__ import annotations

from typing import Any

from jinja2 import Template
from loguru import logger
from pydantic import BaseModel

from services.llm_providers.base import BaseLLMProvider
from services.llm_providers.mock_provider import MockLLMProvider
from services.llm_providers.openai_compatible_provider import OpenAICompatibleLLMProvider
from services.llm_providers.volcengine_provider import VolcEngineArkLLMProvider
from settings import LLMSettings, _llm_api_key, _llm_base_url, get_settings


def render_prompt(template: str, values: dict[str, Any]) -> str:
    return Template(template).render(values)


class LLMService:
    def __init__(self, overrides: Any | None = None) -> None:
        self.settings = merge_llm_settings(overrides)
        self._provider = build_llm_provider(self.settings)

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        logger.info(
            "LLM 调用开始 provider={} model={} purpose={} system_len={} user_len={}",
            self.settings.provider,
            self.settings.model,
            purpose,
            len(system_prompt),
            len(user_prompt),
        )
        if self.settings.provider != "mock" and not self.settings.api_key:
            env_name = api_key_env_name(self.settings.provider)
            raise RuntimeError(f"{env_name} is required when LLM_PROVIDER={self.settings.provider}")

        content = self._provider.invoke(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            purpose=purpose,
        )
        logger.info(
            "LLM 响应完成 provider={} model={} purpose={} response_len={}",
            self.settings.provider,
            self.settings.model,
            purpose,
            len(content),
        )
        return content


def api_key_env_name(provider: str) -> str:
    provider_env = {
        "dashscope": "DASHSCOPE_API_KEY",
        "volcengine": "VOLCENGINE_API_KEY or ARK_API_KEY",
        "kimi": "KIMI_API_KEY",
        "openai": "OPENAI_API_KEY",
    }
    return provider_env.get(provider, "provider-specific API key")


def build_llm_provider(settings: LLMSettings) -> BaseLLMProvider:
    if settings.provider == "mock":
        return MockLLMProvider(settings)
    if settings.provider == "volcengine":
        return VolcEngineArkLLMProvider(settings)
    return OpenAICompatibleLLMProvider(settings)


def merge_llm_settings(overrides: Any | None = None) -> LLMSettings:
    base = get_settings().llm
    if overrides is None:
        return base

    if isinstance(overrides, BaseModel):
        override_data = overrides.model_dump(exclude_none=True)
    elif isinstance(overrides, dict):
        override_data = {key: value for key, value in overrides.items() if value is not None}
    else:
        override_data = {}

    llm_override_keys = {"provider", "model", "base_url", "api_key", "temperature", "max_tokens"}
    data = {key: value for key, value in override_data.items() if key in llm_override_keys}
    if not data:
        return base

    provider = data.get("provider", base.provider)
    if provider != base.provider:
        base = LLMSettings(
            provider=provider,
            model=data.get("model") or base.model,
            base_url=data.get("base_url") or _llm_base_url(provider),
            api_key=data.get("api_key") or _llm_api_key(provider),
            temperature=data.get("temperature", base.temperature),
            max_tokens=data.get("max_tokens", base.max_tokens),
        )
        data = {key: value for key, value in data.items() if key != "provider"}

    return base.model_copy(update=data)


def get_llm_service(overrides: Any | None = None) -> LLMService:
    return LLMService(overrides)
