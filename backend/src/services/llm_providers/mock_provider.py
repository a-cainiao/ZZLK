"""Mock LLM provider for local development."""
from __future__ import annotations

import json

from services.llm_providers.base import BaseLLMProvider
from services.llm_types import LLMRawResult


class MockLLMProvider(BaseLLMProvider):
    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        if purpose == "script":
            return self._result(
                purpose,
                "清晨，城市天际线被第一缕阳光照亮。镜头掠过街道、行人和正在启动的店铺，"
                "旁白讲述这座城市从夜色中醒来。随后画面切到地铁、办公室和街边咖啡，展现"
                "高效而温暖的生活节奏。傍晚，灯光逐一点亮，主角站在观景平台回望城市，"
                "旁白收束：每一次出发，都让城市更有光。",
            )
        if purpose == "elements":
            return self._json_result(
                purpose,
                [
                    {"type": "scene", "name": "城市天际线", "description": "清晨日光中的现代城市高楼"},
                    {"type": "scene", "name": "繁忙街道", "description": "行人、店铺、车辆交织的城市街道"},
                    {"type": "role", "name": "城市青年", "description": "自信、温和、现代感的年轻人"},
                ],
            )
        if purpose == "storyboard":
            return self._json_result(
                purpose,
                [
                    {
                        "scene_index": 1,
                        "description": "清晨城市天际线被阳光照亮，镜头缓慢推进。",
                        "duration": 5,
                        "shot_type": "远景",
                        "camera_movement": "推镜头",
                    },
                    {
                        "scene_index": 2,
                        "description": "街道逐渐热闹，行人和店铺形成有序节奏。",
                        "duration": 5,
                        "shot_type": "中景",
                        "camera_movement": "跟镜头",
                    },
                    {
                        "scene_index": 3,
                        "description": "夜幕降临，城市灯光亮起，主角回望城市。",
                        "duration": 5,
                        "shot_type": "近景",
                        "camera_movement": "拉镜头",
                    },
                ],
            )
        if purpose == "quality":
            return self._json_result(
                purpose,
                {
                    "overall_score": 0.9,
                    "is_passed": True,
                    "details": "mock 模式下所有片段生成完整，分镜数量与视频片段数量一致。",
                },
            )
        return self._result(purpose, "")

    def _json_result(self, purpose: str, value: object) -> LLMRawResult:
        return self._result(purpose, json.dumps(value, ensure_ascii=False), raw=value)

    def _result(self, purpose: str, text: str, raw: object | None = None) -> LLMRawResult:
        return LLMRawResult(
            text=text,
            raw=raw if raw is not None else {"text": text},
            provider=self.settings.provider,
            model=self.settings.model,
            metadata={"purpose": purpose, "client": "mock"},
        )
