"""Mock LLM provider for local development."""
from __future__ import annotations

import json

from services.llm_providers.base import BaseLLMProvider
from services.llm_types import LLMRawResult


class MockLLMProvider(BaseLLMProvider):
    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        if purpose == "outline":
            return self._result(
                purpose,
                "围绕一位城市青年在傍晚到夜色中的沿江散步展开，整体情绪轻快、治愈、带一点生活松弛感。"
                "主要场景包括蓝调时刻的城市天际线、逐渐热闹的街道与夜市、跨江大桥和江面灯影。"
                "视频采用竖屏短视频节奏，先建立人物与城市氛围，再用生活化闪回呈现城市烟火气，最后回到主角的温柔感受。"
                "声音以轻快钢琴 BGM 为主，辅以风声、车流、人群和摊位环境音。",
            )
        if purpose == "story":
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
                        "title": "晨光开场",
                        "scene": "城市天际线",
                        "description": "清晨城市天际线被第一缕阳光照亮，建立明亮、轻快的开场氛围。",
                        "duration": 3,
                        "shot_type": "远景",
                        "camera_movement": "缓慢推镜头",
                        "visual_action": "阳光从高楼边缘升起并照亮城市轮廓",
                        "ai_visual_prompt": "9:16竖屏，清晨日光中的现代城市天际线，暖色阳光照亮高楼边缘，天空清透，画面主体居中，无文字无水印",
                        "dialogue_or_voiceover": "旁白：这座城市，正在醒来。",
                        "sfx": "轻微风声，远处车流声",
                        "caption": "清晨的第一束光",
                        "editing_note": "作为开场建立城市气质，接快切街道镜头",
                        "requirements": ["9:16竖屏构图", "主体居中", "字幕位于安全区", "文字后期叠加"],
                    },
                    {
                        "scene_index": 2,
                        "title": "街道苏醒",
                        "scene": "繁忙街道",
                        "description": "街道逐渐热闹，行人与刚开门的店铺形成有序生活节奏。",
                        "duration": 3,
                        "shot_type": "中景",
                        "camera_movement": "跟镜头",
                        "visual_action": "一位城市青年从店铺门前走过",
                        "ai_visual_prompt": "9:16竖屏，早晨城市街道，店铺开门，少量行人经过，一位城市青年从画面中心走过，暖色自然光，生活化写实，无文字无水印",
                        "dialogue_or_voiceover": "旁白：每个普通早晨，都有新的出发。",
                        "sfx": "脚步声，店铺卷帘门声，低声人群环境音",
                        "caption": "街头烟火气",
                        "editing_note": "承接开场，节奏轻快",
                        "requirements": ["9:16竖屏构图", "人物手指正常", "字幕位于安全区", "文字后期叠加"],
                    },
                    {
                        "scene_index": 3,
                        "title": "通勤切入",
                        "scene": "地铁入口",
                        "description": "城市青年快步走进地铁入口，表现高效的日常节奏。",
                        "duration": 3,
                        "shot_type": "中近景",
                        "camera_movement": "手持跟拍",
                        "visual_action": "城市青年从画面中心快步走入地铁入口",
                        "ai_visual_prompt": "9:16竖屏，早高峰城市地铁入口，一位城市青年从画面中心快步走入，背景有少量通勤人群，写实暖色调，无文字无水印",
                        "dialogue_or_voiceover": "旁白：步履匆忙，也有自己的方向。",
                        "sfx": "脚步声，地铁提示音，城市环境音",
                        "caption": "高效的一天开始了",
                        "editing_note": "用跟拍增强节奏，连接办公室生活",
                        "requirements": ["9:16竖屏构图", "主体居中", "字幕位于安全区", "文字后期叠加"],
                    },
                    {
                        "scene_index": 4,
                        "title": "咖啡片刻",
                        "scene": "街边咖啡店",
                        "description": "一杯咖啡被递到主角手中，给快节奏加入温暖生活细节。",
                        "duration": 2,
                        "shot_type": "特写",
                        "camera_movement": "静止",
                        "visual_action": "店员把一杯热咖啡递到主角手中",
                        "ai_visual_prompt": "9:16竖屏，街边咖啡店窗口特写，一杯热咖啡被递到年轻人手中，杯口有轻微热气，暖色自然光，手部自然，无文字无水印",
                        "dialogue_or_voiceover": "",
                        "sfx": "纸杯轻碰声，街边低声人群声",
                        "caption": "忙里也有一点暖",
                        "editing_note": "插入生活细节，缓和节奏",
                        "requirements": ["9:16竖屏构图", "手指正常", "字幕位于安全区", "文字后期叠加"],
                    },
                    {
                        "scene_index": 5,
                        "title": "灯光亮起",
                        "scene": "傍晚街道",
                        "description": "傍晚街灯和楼宇灯光逐一点亮，城市从白天转入夜色。",
                        "duration": 3,
                        "shot_type": "远景",
                        "camera_movement": "延时感固定镜头",
                        "visual_action": "街灯和楼宇灯光逐渐亮起",
                        "ai_visual_prompt": "9:16竖屏，傍晚城市街道远景，街灯和楼宇窗灯逐渐亮起，天空蓝调时刻，车流形成柔和光线，写实电影感，无文字无水印",
                        "dialogue_or_voiceover": "旁白：当夜色亮起，城市有了另一种温柔。",
                        "sfx": "车流声，远处人声，音乐情绪抬起",
                        "caption": "夜色亮起来",
                        "editing_note": "作为日夜转换镜头，进入结尾情绪",
                        "requirements": ["9:16竖屏构图", "画面稳定", "字幕位于安全区", "文字后期叠加"],
                    },
                    {
                        "scene_index": 6,
                        "title": "夜色收束",
                        "scene": "观景平台",
                        "description": "夜幕降临，城市灯光亮起，主角站在观景平台回望城市。",
                        "duration": 4,
                        "shot_type": "近景",
                        "camera_movement": "缓慢拉镜头",
                        "visual_action": "主角回头望向远处灯光",
                        "ai_visual_prompt": "9:16竖屏，傍晚观景平台，现代城市夜景灯光逐渐亮起，一位城市青年背对镜头后轻轻回头，暖色写实电影感，无文字无水印",
                        "dialogue_or_voiceover": "旁白：每一次出发，都让城市更有光。",
                        "sfx": "远处车流声，轻柔音乐收束",
                        "caption": "每一次出发，都有光",
                        "editing_note": "情绪收束，适合接片尾落版",
                        "requirements": ["9:16竖屏构图", "主体居中", "字幕位于安全区", "文字后期叠加"],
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
