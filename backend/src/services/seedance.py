"""Seedance 2.0 capabilities shared by the workbench, clip orders and the Ark adapter.

https://console.volcengine.com/ark/region:cn-beijing/docs/create-video-generation-task-api
The 480p pixel grid differs between model families. Do not infer it from the label.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MINI = "doubao-seedance-2-0-mini-260615"
FAST = "doubao-seedance-2-0-fast-260128"
STANDARD = "doubao-seedance-2-0-260128"
Resolution = Literal["480p", "720p", "1080p", "4k"]
RESOLUTIONS = ("480p", "720p", "1080p", "4k")
# Only aspect ratios exposed by the workbench.
PIXELS = {
    "16:9": {"480p": (864, 496), "720p": (1280, 720), "1080p": (1920, 1080), "4k": (3840, 2160)},
    "1:1": {"480p": (640, 640), "720p": (960, 960), "1080p": (1440, 1440), "4k": (2880, 2880)},
}
PIXELS["9:16"] = {key: (h, w) for key, (w, h) in PIXELS["16:9"].items()}
MODELS = {
    MINI: ("Mini", "经济试镜", "480p"),
    FAST: ("Fast", "日常制作", "720p"),
    STANDARD: ("标准版", "精品制作", "1080p"),
}


def resolutions(model: str) -> tuple[str, ...]:
    if model == STANDARD or model.startswith(("doubao-seedance-2-5-26", "doubao-seedance-2-0-26")):
        return RESOLUTIONS
    # Keep custom endpoints and older model IDs available, without assuming UHD support.
    return RESOLUTIONS[:2]


def validate_spec(model: str, resolution: str, duration: int | None = None) -> None:
    if resolution not in resolutions(model):
        name = MODELS[model][0] if model in MODELS else "当前模型"
        raise ValueError(f"{name} 不支持 {resolution}，请选择 {' / '.join(resolutions(model))}")
    if duration is not None and model.startswith("doubao-seedance-2-0-") and not 4 <= duration <= 15:
        raise ValueError(f"时长 {duration} 秒不符合 Seedance 2.0 的 4 至 15 秒要求，请先调整分镜")


class VideoChoice(BaseModel):
    """Only allow catalog IDs or an empty alias for the operator-configured model."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    model: str = Field(max_length=80)
    resolution: Resolution

    @model_validator(mode="after")
    def supported(self):
        if self.model:
            if self.model not in MODELS:
                raise ValueError("请选择已支持的视频模型，自定义模型请在工作台设置中配置")
            validate_spec(self.model, self.resolution)
        return self


@dataclass(frozen=True)
class VideoDefaults:
    model: str = MINI
    resolution: str = "480p"
    budget_fen: int | None = None

    def resolve(self, choice: VideoChoice | None) -> tuple[str, str]:
        if not choice:
            return self.model, self.resolution
        return choice.model or self.model, choice.resolution

    def catalog(self) -> dict:
        return dict(models=[dict(id=model, label=name, preset=preset, recommended=recommended,
                                 resolutions=resolutions(model))
                            for model, (name, preset, recommended) in MODELS.items()],
                    default_model=self.model, default_resolution=self.resolution,
                    default_resolutions=resolutions(self.model), budget_fen=self.budget_fen)


def shot_spec(plan, index: int, defaults: VideoDefaults) -> tuple[str, str]:
    choice = (plan.video_choices.get(index) or plan.video_choice or plan.settings.video_overrides.get(index)
              or plan.settings.video_config)
    return defaults.resolve(choice)
