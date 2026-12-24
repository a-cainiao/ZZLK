"""Shared tool contracts. Documents only select server-defined tools and parameters."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from shutil import which
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


Kind = Literal["text", "image", "video"]


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class FrameParameters(Parameters):
    seconds: float = Field(default=0, ge=0, lt=1800, title="截取时间（秒）")


class TrimParameters(Parameters):
    start: float = Field(default=0, ge=0, lt=1800, title="开始时间（秒）")
    length: float = Field(default=1, ge=.1, le=1800, title="截取时长（秒）")


class CropParameters(Parameters):
    aspect: Literal["1:1", "9:16", "16:9", "4:3", "3:4", "21:9"] = Field(default="1:1", title="裁剪比例")
    anchor: Literal["居中", "靠左", "靠右", "靠上", "靠下"] = Field(default="居中", title="保留区域")


class RotateParameters(Parameters):
    turn: Literal["顺时针 90°", "逆时针 90°", "旋转 180°", "水平翻转", "竖直翻转"] = Field(
        default="顺时针 90°", title="旋转方式")


class MediaParameters(Parameters):
    preset: str = Field(default="", pattern=r"^(?:[a-z0-9][a-z0-9_.-]{0,63})?$", title="本机模板")
    seed: int = Field(default=42, ge=0, le=4294967295, title="随机种子")


class TitleParameters(Parameters):
    theme: Literal["暮色山海", "极光波纹"] = Field(default="暮色山海", title="画面风格")
    subtitle: str = Field(default="", max_length=36, title="副标题")


class StageParameters(Parameters):
    """Metres and degrees, independent of any particular preview engine."""
    setup: Literal["双人对话", "单人站位", "产品陈列"] = Field(default="双人对话", title="布景")
    light: Literal["日光", "暖调", "夜景"] = Field(default="日光", title="灯光")
    azimuth: float = Field(default=20, ge=-180, le=180, title="环绕角度")
    pitch: float = Field(default=9, ge=-15, le=80, title="俯仰角度")
    distance: float = Field(default=5.5, ge=1.5, le=16, title="拍摄距离")
    focal: float = Field(default=38, ge=16, le=120, title="焦距")
    aim_x: float = Field(default=0, ge=-3, le=3, title="取景中心")
    aim_y: float = Field(default=1.05, ge=0.1, le=3, title="取景高度")
    key_light: float = Field(default=-55, ge=-180, le=180, title="主光方向")
    a_x: float = Field(default=-0.85, ge=-3, le=3, title="主体 A 左右")
    a_z: float = Field(default=0.15, ge=-3, le=3, title="主体 A 前后")
    a_turn: float = Field(default=65, ge=-180, le=180, title="主体 A 朝向")
    b_x: float = Field(default=0.85, ge=-3, le=3, title="主体 B 左右")
    b_z: float = Field(default=-0.15, ge=-3, le=3, title="主体 B 前后")
    b_turn: float = Field(default=-55, ge=-180, le=180, title="主体 B 朝向")


@dataclass(frozen=True)
class Tool:
    id: str
    label: str
    category: str
    description: str
    output: Kind
    inputs: dict[Kind, int]
    executor: str
    parameters: type[Parameters] = Parameters
    version: int = 1
    binaries: tuple[str, ...] = ()
    resource: str = ""
    transport: Literal["server", "browser.frames", "browser.still"] = "server"
    editor: str = "fields"

    def unavailable(self) -> str:
        missing = [name for name in self.binaries if not which(name)]
        return "请先安装 " + "、".join(missing) if missing else ""

    def describe(self) -> dict:
        return dict(id=self.id, version=self.version, label=self.label, category=self.category,
                    description=self.description, output=self.output, inputs=self.inputs,
                    parameters=self.parameters.model_json_schema()["properties"],
                    executor=self.executor, transport=self.transport, editor=self.editor, unavailable=self.unavailable())


TOOLS = {item.id: item for item in (
    Tool("text", "文本", "基础节点", "写下提示词或分镜描述", "text", {}, "manual"),
    Tool("image", "图片", "基础节点", "文生图、参考图或本地图片", "image", {"text": 500, "image": 14},
         "media", MediaParameters),
    Tool("video", "视频", "基础节点", "首帧、首尾帧或多图参考", "video", {"text": 500, "image": 9},
         "media", MediaParameters),
    Tool("video.frame", "片段截图", "视频编辑", "提取指定时刻的画面，继续做图或视频", "image",
         {"video": 1}, "ffmpeg.video", FrameParameters, binaries=("ffmpeg", "ffprobe"), resource="local"),
    Tool("video.trim", "片段截取", "视频编辑", "指定起点和时长，另存为 MP4 片段", "video",
         {"video": 1}, "ffmpeg.video", TrimParameters, binaries=("ffmpeg", "ffprobe"), resource="export"),
    Tool("image.crop", "图片裁剪", "图片编辑", "调整画幅和保留区域，原图不变", "image",
         {"image": 1}, "ffmpeg.image", CropParameters, binaries=("ffmpeg",), resource="local"),
    Tool("image.rotate", "图片旋转", "图片编辑", "转正画面，或水平、竖直翻转", "image",
         {"image": 1}, "ffmpeg.image", RotateParameters, binaries=("ffmpeg",), resource="local"),
    Tool("motion.title", "代码片头", "创作工具", "代码成片 · 制作 5 秒静音 MP4 片头", "video",
         {"text": 1}, "motion.title", TitleParameters, binaries=("ffmpeg", "ffprobe"), resource="export",
         transport="browser.frames", editor="motion.title"),
    Tool("stage.camera", "3D Box", "创作工具", "用三维场景调整站位、机位和灯光，输出参考图", "image",
         {}, "stage.camera", StageParameters, resource="local", transport="browser.still", editor="stage.camera"),
)}


def installed(identifier: str, version: int) -> Tool | None:
    """Reading older/newer content is allowed; resolving an executor always requires a match."""
    tool = TOOLS.get(identifier)
    return tool if tool and tool.version == version else None


def tool_for(identifier: str, version: int) -> Tool:
    tool = installed(identifier, version)
    if tool is None:
        raise ValueError("本服务缺少对应版本的工具，此节点只读，不能运行")
    return tool


def validate_params(identifier: str, version: int, kind: Kind, params: dict) -> dict:
    """Preserve only inert, bounded metadata when a tool's parameter schema is absent."""
    tool = TOOLS.get(identifier)
    if tool and tool.output != kind:
        raise ValueError("工具与输出类型不匹配")
    if tool and tool.version == version:
        return tool.parameters.model_validate(params).model_dump()

    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]*", identifier) or identifier in {"constructor", "prototype"}:
        raise ValueError("工具编号无效")
    for key, value in params.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", key)
                or key.lower() in {"constructor", "prototype", "script", "code", "command", "module", "path",
                                   "url", "endpoint", "base_url", "token", "secret", "api_key", "confirmation"}):
            raise ValueError("只读工具参数名无效")
        if isinstance(value, str):
            if len(value) > 6000:
                raise ValueError("只读工具的文字参数过长")
        elif type(value) not in {int, float} or abs(value) > 2**53 - 1 or not math.isfinite(value):
            raise ValueError("只读工具仅支持有限数字或文字参数")
    return params
