"""Unified LLM adapter entrypoint."""
from __future__ import annotations

from typing import Any

from jinja2 import Template
from loguru import logger
from pydantic import BaseModel, TypeAdapter, ValidationError

from services.llm_providers.base import BaseLLMProvider
from services.llm_providers.mock_provider import MockLLMProvider
from services.llm_providers.openai_compatible_provider import OpenAICompatibleLLMProvider
from services.llm_providers.studio_http import StudioHTTPProvider
from services.llm_providers.volcengine_provider import VolcEngineArkLLMProvider
from services.json_utils import parse_json_strict
from services.llm_types import LLMRawResult, LLMStructuredParseError
from services.studio_models import current_text
from services.studio_usage import measure_call, token_usage
from settings import LLMSettings, _llm_api_key, _llm_base_url, get_settings
from workflow_labels import purpose_label


def render_prompt(template: str, values: dict[str, Any]) -> str:
    return Template(template).render(values)


class LLMService:
    def __init__(self, overrides: Any | None = None) -> None:
        self.settings = merge_llm_settings(overrides)
        self._provider = build_llm_provider(self.settings)

    def invoke_raw(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        logger.info(
            "LLM 调用开始 provider={} model={} purpose={} purpose_name={} system_len={} user_len={}",
            self.settings.provider,
            self.settings.model,
            purpose,
            purpose_label(purpose),
            len(system_prompt),
            len(user_prompt),
        )
        if self.settings.provider != "mock" and not self.settings.api_key:
            env_name = api_key_env_name(self.settings.provider)
            raise RuntimeError(f"{env_name} is required when LLM_PROVIDER={self.settings.provider}")

        with measure_call(purpose, self.settings.provider) as record:
            result = self._provider.invoke(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                purpose=purpose,
            )
            record.update(token_usage(result.usage))
        logger.info(
            "LLM 响应完成 provider={} model={} purpose={} purpose_name={} response_len={} client={} finish_reason={}",
            self.settings.provider,
            self.settings.model,
            purpose,
            purpose_label(purpose),
            len(result.text),
            result.metadata.get("client", ""),
            result.finish_reason or "",
        )
        return result

    def invoke_text(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        return self.invoke_raw(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose).text

    def invoke_json(self, *, system_prompt: str, user_prompt: str, purpose: str) -> Any:
        raw = self.invoke_raw(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose)
        try:
            return parse_json_strict(raw.text)
        except ValueError as exc:
            logger.warning(
                "LLM JSON 解析失败 provider={} model={} purpose={} purpose_name={} response_len={}",
                self.settings.provider,
                self.settings.model,
                purpose,
                purpose_label(purpose),
                len(raw.text),
            )
            raise LLMStructuredParseError(
                provider=self.settings.provider,
                model=self.settings.model,
                purpose=purpose,
                message=str(exc),
                raw_text=raw.text,
            ) from exc

    def invoke_model(self, *, system_prompt: str, user_prompt: str, purpose: str, schema: Any) -> Any:
        data = self.invoke_json(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose)
        schema_name = getattr(schema, "__name__", str(schema))
        try:
            return TypeAdapter(schema).validate_python(data)
        except ValidationError as exc:
            logger.warning(
                "LLM 结构化校验失败 provider={} model={} purpose={} purpose_name={} schema={} errors={}",
                self.settings.provider,
                self.settings.model,
                purpose,
                purpose_label(purpose),
                schema_name,
                exc.errors(include_input=False, include_context=False),
            )
            raise LLMStructuredParseError(
                provider=self.settings.provider,
                model=self.settings.model,
                purpose=purpose,
                schema_name=schema_name,
                message=str(exc),
                raw_text=str(data),
            ) from exc

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        return self.invoke_text(system_prompt=system_prompt, user_prompt=user_prompt, purpose=purpose)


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
    if current_text() is not None:
        return StudioHTTPProvider(settings)
    if settings.provider == "volcengine":
        return VolcEngineArkLLMProvider(settings)
    return OpenAICompatibleLLMProvider(settings)


def merge_llm_settings(overrides: Any | None = None) -> LLMSettings:
    # A per-stage override must never redirect an interactive profile's credential.
    profile = current_text()
    if profile is not None:
        return profile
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
            model=data.get("model") or default_llm_model(provider),
            base_url=data.get("base_url") or _llm_base_url(provider),
            api_key=data.get("api_key") or _llm_api_key(provider),
            temperature=data.get("temperature", base.temperature),
            max_tokens=data.get("max_tokens", base.max_tokens),
        )
        data = {key: value for key, value in data.items() if key != "provider"}

    return base.model_copy(update=data)


def get_llm_service(overrides: Any | None = None) -> LLMService:
    return LLMService(overrides)


def default_llm_model(provider: str) -> str:
    return {
        "dashscope": "qwen-plus",
        "volcengine": "doubao-seed-2-0-pro-260215",
        "openai": "gpt-4.1-mini",
        "kimi": "moonshot-v1-8k",
    }.get(provider, "doubao-seed-2-0-pro-260215")
