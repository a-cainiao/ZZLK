"""Common LLM provider contract."""
from __future__ import annotations

from abc import ABC, abstractmethod

from services.llm_types import LLMRawResult
from settings import LLMSettings


class BaseLLMProvider(ABC):
    def __init__(self, settings: LLMSettings) -> None:
        self.settings = settings

    @abstractmethod
    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        raise NotImplementedError
