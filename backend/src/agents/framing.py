"""Shared framing constraints for offline drafting and model-generated shots."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Framing:
    full_body: bool
    occupancy: int | None
    no_closeups: bool

    @property
    def direction(self) -> str:
        if self.full_body:
            size = f"人物占画面高度约{self.occupancy}%，" if self.occupancy else ""
            return f"全身全景，{size}头顶与鞋底完整入画，四周留出动作空间"
        return "保持完整构图，不切局部特写" if self.no_closeups else ""

    def conflicts(self, text: str) -> bool:
        if not (self.full_body or self.no_closeups):
            return False
        forbidden = r"特写|近景|半身|中景|大头照" if self.full_body else r"特写|大头照"
        for clause in re.split(r"[,。;\n]", unicodedata.normalize("NFKC", text)):
            if re.search(r"不用|禁止|无需|不要|不做|避免|不切|拒绝|不得|不拍|不出现|不使用|无.{0,4}特写", clause):
                continue
            if re.search(forbidden, clause):
                return True
            if self.occupancy and any(int(m[1]) != self.occupancy for m in _OCCUPANCY.finditer(clause)):
                return True
        return False

    def check(self, shot) -> None:
        fields = (shot.shot_type if "shot_type" in shot.model_fields_set else "", shot.description,
                  shot.ai_visual_prompt, shot.first_frame_intent, shot.last_frame_intent,
                  shot.seedance_prompt, shot.camera_movement, shot.visual_action, shot.motion_between_frames)
        if any(self.conflicts(text) for text in fields):
            raise ValueError(f"分镜构图不符，第 {shot.scene_index} 镜须{self.direction}，请同步修正景别和画面提示词")
        if self.full_body:
            shot.shot_type = "全身全景"
            for name in ("description", "ai_visual_prompt", "first_frame_intent", "last_frame_intent", "seedance_prompt"):
                value = getattr(shot, name)
                if value and ("全身" not in value or self.occupancy and f"{self.occupancy}%" not in value):
                    setattr(shot, name, value.rstrip("。") + "。" + self.direction + "。")


_OCCUPANCY = re.compile(r"(?:全身|人物|舞者|主体|身高|人像|占|站)[^。，,；;\n]{0,10}?(\d{1,3})\s*%")


def framing(*parts: str) -> Framing:
    text = unicodedata.normalize("NFKC", "，".join(parts))
    positive = re.sub(r"(?:不要|不用|避免|禁止|无需|不拍|拒绝)[^，,。；;\n]*", "", text)
    full = bool(re.search(r"全身|从头到脚|头脚完整|足底.*入画", positive))
    size = _OCCUPANCY.search(positive) if full else None
    veto = bool(re.search(r"(?:不要|不用|避免|禁止|无需|不拍|拒绝|不切|不做)[^，,。；;\n]{0,16}特写", text))
    return Framing(full, int(size[1]) if size and 0 < int(size[1]) <= 100 else None, veto)
