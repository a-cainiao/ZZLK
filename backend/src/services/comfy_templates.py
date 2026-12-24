"""Server-managed, versioned ComfyUI API graphs. The canvas never supplies a graph."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from services.canvas_orders import Target
from services.studio_runtime import fingerprint
from settings import PROJECT_ROOT

# Keep the first profile set deliberately small. Adding new local model families
# extends this list, without giving project archives a way to install custom nodes.
NODES = {
    "CheckpointLoaderSimple", "CLIPTextEncode", "EmptyLatentImage", "KSampler", "VAEDecode",
    "LoadImage", "VAEEncode", "ImageScale", "SaveImage", "SaveVideo", "CreateVideo",
    "CLIPLoader", "UNETLoader", "VAELoader", "ModelSamplingSD3", "WanImageToVideo",
    "CLIPVisionLoader", "CLIPVisionEncode",
}
SLOTS = {
    "$prompt": {("CLIPTextEncode", "text")},
    "$seed": {("KSampler", "seed")},
    "$steps": {("KSampler", "steps")},
    "$image": {("LoadImage", "image")},
    **{"$" + k: {(n, k) for n in ("EmptyLatentImage", "ImageScale", "WanImageToVideo")}
       for k in ("width", "height")},
}
MODEL_FIELDS = {"ckpt_name", "unet_name", "clip_name", "vae_name"}
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Block(Spec):
    class_type: str
    inputs: dict[str, str | int | float | bool | list[str | int]] = Field(max_length=32)


class Template(Spec):
    id: Identifier
    name: str = Field(min_length=1, max_length=50)
    version: int = Field(ge=1)
    steps: int = Field(ge=1, le=100)
    landscape: list[int] = Field(min_length=2, max_length=2)
    square: int = Field(ge=256, le=2048, multiple_of=16)
    output: str
    graph: dict[str, Block] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def check_graph(self):
        w, h = self.landscape
        if any(size < 256 or size > 2048 or size % 16 for size in (w, h)) or w * 9 != h * 16:
            raise ValueError("横版尺寸需为 16 的倍数且符合 16:9")
        if self.output not in self.graph or self.graph[self.output].class_type not in {"SaveImage", "SaveVideo"}:
            raise ValueError("缺少输出节点")
        slots = set()
        for key, node in self.graph.items():
            kind = node.class_type
            if not re.fullmatch(r"[0-9]{1,6}", key) or kind not in NODES:
                raise ValueError("不允许的节点")
            if kind.startswith("Save") and key != self.output:
                raise ValueError("必须只有一个保存节点")
            if kind == "LoadImage" and node.inputs.get("image") != "$image":
                raise ValueError("只能读取本次授权的项目图片")
            if kind == "CreateVideo" and "audio" in node.inputs:
                raise ValueError("只支持静音视频")
            if kind == "KSampler" and (node.inputs.get("seed"), node.inputs.get("steps")) != ("$seed", "$steps"):
                raise ValueError("采样器必须使用模板指定种子和步数")
            if node.inputs.get("batch_size", 1) != 1:
                raise ValueError("仅支持单次单个输出")
            if kind == "WanImageToVideo" and not 1 <= int(node.inputs.get("length", 0)) <= 161:
                raise ValueError("模板视频帧数必须在 1 到 161 之间")
            for field, value in node.inputs.items():
                if isinstance(value, list):
                    if (len(value) != 2 or not isinstance(value[0], str) or value[0] not in self.graph
                            or type(value[1]) is not int or value[1] < 0):
                        raise ValueError("无效的 ComfyUI 节点连接")
                elif field in MODEL_FIELDS:
                    if not isinstance(value, str) or not value.endswith(".safetensors") or ".." in value or any(
                            c in value for c in (":", "/", "\\")):
                        raise ValueError("请使用已安装的 safetensors 文件名")
                elif isinstance(value, str) and value.startswith("$"):
                    if (kind, field) not in SLOTS.get(value, set()):
                        raise ValueError("模板参数映射错误")
                    slots.add(value)
        if not (set(SLOTS) - {"$image"}).issubset(slots):
            raise ValueError("缺少提示词、种子、尺寸或步数")
        return self

    @property
    def kind(self):
        return "image" if self.graph[self.output].class_type == "SaveImage" else "video"

    @property
    def needs_image(self):
        return any(b.class_type == "LoadImage" for b in self.graph.values())

    def dimensions(self, ratio):
        w, h = self.landscape
        return {"16:9": (w, h), "9:16": (h, w), "1:1": (self.square, self.square)}[ratio]

    def expand(self, *, prompt, seed, ratio, image, prefix):
        w, h = self.dimensions(ratio)
        values = {"$prompt": prompt, "$seed": seed, "$steps": self.steps, "$image": image,
                  "$width": w, "$height": h}
        graph = {}
        for key, node in self.graph.items():
            inputs = {k: values.get(v, v) if isinstance(v, str) else v for k, v in node.inputs.items()}
            graph[key] = dict(class_type=node.class_type, inputs=inputs)
        graph[self.output]["inputs"]["filename_prefix"] = prefix
        return graph


def enabled() -> bool:
    return os.getenv("CANVAS_COMFY_ENABLED", "").strip().lower() in {"true", "1", "yes", "on"}


def port() -> int:
    value = os.getenv("CANVAS_COMFY_PORT", "8188")
    if not re.fullmatch("[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
        raise ValueError("请检查 CANVAS_COMFY_PORT")
    return int(value)


def _templates() -> dict[str, Template]:
    if not enabled():
        return {}
    folder = PROJECT_ROOT / os.getenv("CANVAS_COMFY_WORKFLOWS", "runtime/comfyui")
    if not folder.is_dir():
        raise ValueError("请在后端设置 ComfyUI 模板目录")
    result = {}
    for path in sorted(folder.glob("*.json")):
        try:
            if path.is_symlink() or path.stat().st_size > 256 * 1024 or len(result) >= 32:
                raise ValueError("模板数量或大小超限")
            item = Template.model_validate_json(path.read_bytes())
            if item.id in result:
                raise ValueError("模板标识重复")
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"请检查 ComfyUI 模板 {path.name[:80]} 的标识、节点与参数") from exc
        result[item.id] = item
    if not result:
        raise ValueError("请先安装已审核的 ComfyUI 模板")
    return result


def describe(item: Template) -> Target:
    blocks = list(item.graph.values())
    models = [v for b in blocks for k, v in b.inputs.items() if k in MODEL_FIELDS]
    frames = next((b.inputs["length"] for b in blocks if b.class_type == "WanImageToVideo"), None)
    fps = next((b.inputs.get("fps") for b in blocks if b.class_type == "CreateVideo"), None)
    if item.kind == "video" and (type(frames) is not int or type(fps) not in (int, float) or not 1 <= fps <= 60):
        raise ValueError("请核对 ComfyUI 视频模板的帧数与帧率")
    return Target(id=item.id, name=item.name, kind=item.kind, version=item.version,
                  needs_image=item.needs_image, steps=item.steps, output=item.output,
                  digest=fingerprint([port(), item.model_dump()]), models=models, frames=frames, fps=fps)


def catalog() -> tuple[list[dict], str]:
    """Listing tools never probes a GPU or contacts a network endpoint."""
    try:
        return [describe(t).model_dump() for t in _templates().values()], ""
    except (ValueError, OSError) as exc:
        return [], str(exc) if isinstance(exc, ValueError) else "无法读取本机模型配置"


def resolve(identifier: str) -> tuple[Template, Target]:
    item = _templates().get(identifier)
    if not item:
        raise ValueError("本机 ComfyUI 未启用或缺少所选模板，请检查项目服务器设置")
    return item, describe(item)
