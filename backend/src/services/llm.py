"""LLM adapter with mock and OpenAI-compatible modes."""
from __future__ import annotations

import json
from typing import Any

from jinja2 import Template
from langchain_core.messages import HumanMessage, SystemMessage

from settings import get_settings


def render_prompt(template: str, values: dict[str, Any]) -> str:
    return Template(template).render(values)


class LLMService:
    def __init__(self) -> None:
        self.settings = get_settings().llm
        self._client: Any | None = None

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> str:
        if self.settings.provider == "mock":
            return self._mock_response(user_prompt=user_prompt, purpose=purpose)

        if not self.settings.api_key:
            raise RuntimeError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")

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

    def _mock_response(self, *, user_prompt: str, purpose: str) -> str:
        if purpose == "script":
            return (
                "清晨，城市天际线被第一缕阳光照亮。镜头掠过街道、行人和正在启动的店铺，"
                "旁白讲述这座城市从夜色中醒来。随后画面切到地铁、办公室和街边咖啡，展现"
                "高效而温暖的生活节奏。傍晚，灯光逐一点亮，主角站在观景平台回望城市，"
                "旁白收束：每一次出发，都让城市更有光。"
            )
        if purpose == "elements":
            return json.dumps(
                [
                    {"type": "scene", "name": "城市天际线", "description": "清晨日光中的现代城市高楼"},
                    {"type": "scene", "name": "繁忙街道", "description": "行人、店铺、车辆交织的城市街道"},
                    {"type": "role", "name": "城市青年", "description": "自信、温和、现代感的年轻人"},
                ],
                ensure_ascii=False,
            )
        if purpose == "storyboard":
            return json.dumps(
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
                ensure_ascii=False,
            )
        if purpose == "quality":
            return json.dumps(
                {
                    "overall_score": 0.9,
                    "is_passed": True,
                    "details": "mock 模式下所有片段生成完整，分镜数量与视频片段数量一致。",
                },
                ensure_ascii=False,
            )
        return ""


def get_llm_service() -> LLMService:
    return LLMService()
