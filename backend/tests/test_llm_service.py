"""Unit checks for the LLM service boundary."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.llm import LLMService  # noqa: E402
from services.llm_providers.base import BaseLLMProvider  # noqa: E402
from services.llm_providers.openai_compatible_provider import OpenAICompatibleLLMProvider  # noqa: E402
from services.llm_types import LLMRawResult, LLMStructuredParseError  # noqa: E402
from settings import LLMSettings, _llm_base_url, _llm_default_model  # noqa: E402


class _EmptyLangChainClient:
    def invoke(self, messages):
        return {"content": ""}


class _FakeOpenAICompletion:
    def model_dump(self):
        return {
            "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 3},
        }


class _FakeOpenAIClient:
    init_kwargs = {}
    create_kwargs = {}

    def __init__(self, **kwargs):
        _FakeOpenAIClient.init_kwargs = kwargs
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        _FakeOpenAIClient.create_kwargs = kwargs
        return _FakeOpenAICompletion()


class _InvalidJsonProvider(BaseLLMProvider):
    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        return LLMRawResult(text="not json", provider=self.settings.provider, model=self.settings.model)


class _InvalidSchemaProvider(BaseLLMProvider):
    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        return LLMRawResult(text="{}", provider=self.settings.provider, model=self.settings.model)


class _RequiredShape(BaseModel):
    required: int


class LLMServiceTests(unittest.TestCase):
    def test_dashscope_defaults_to_bailian_openai_compatible_endpoint(self) -> None:
        self.assertEqual(_llm_base_url("dashscope"), "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.assertEqual(_llm_default_model("dashscope"), "qwen-plus")

    def test_openai_compatible_provider_uses_sdk_fallback_when_langchain_text_is_empty(self) -> None:
        settings = LLMSettings(
            provider="dashscope",
            model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-key",
        )
        provider = OpenAICompatibleLLMProvider(settings)
        provider._client = _EmptyLangChainClient()

        with patch("openai.OpenAI", _FakeOpenAIClient):
            result = provider.invoke(system_prompt="system", user_prompt="user", purpose="test")

        self.assertEqual(result.text, '{"ok": true}')
        self.assertEqual(result.metadata["client"], "openai-sdk-fallback")
        self.assertEqual(_FakeOpenAIClient.init_kwargs["base_url"], "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.assertEqual(_FakeOpenAIClient.create_kwargs["model"], "qwen-plus")
        self.assertNotIn("max_tokens", _FakeOpenAIClient.create_kwargs)

    def test_openai_compatible_provider_passes_max_tokens_only_when_configured(self) -> None:
        settings = LLMSettings(
            provider="dashscope",
            model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            api_key="test-key",
            max_tokens=8192,
        )
        provider = OpenAICompatibleLLMProvider(settings)
        provider._client = _EmptyLangChainClient()

        with patch("openai.OpenAI", _FakeOpenAIClient):
            provider.invoke(system_prompt="system", user_prompt="user", purpose="test")

        self.assertEqual(_FakeOpenAIClient.create_kwargs["max_tokens"], 8192)

    def test_invoke_json_raises_structured_error_for_invalid_json(self) -> None:
        service = LLMService({"provider": "mock"})
        service._provider = _InvalidJsonProvider(service.settings)

        with self.assertRaises(LLMStructuredParseError) as context:
            service.invoke_json(system_prompt="", user_prompt="", purpose="elements")

        self.assertIn("provider=mock", str(context.exception))
        self.assertIn("purpose=elements", str(context.exception))

    def test_invoke_model_raises_structured_error_for_schema_validation_failure(self) -> None:
        service = LLMService({"provider": "mock"})
        service._provider = _InvalidSchemaProvider(service.settings)

        with self.assertRaises(LLMStructuredParseError) as context:
            service.invoke_model(system_prompt="", user_prompt="", purpose="elements", schema=_RequiredShape)

        self.assertIn("schema=_RequiredShape", str(context.exception))
        self.assertIn("provider=mock", str(context.exception))


if __name__ == "__main__":
    unittest.main()
