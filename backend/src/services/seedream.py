"""Ark image capabilities and safe diagnostics, shared by preview and dispatch."""
from __future__ import annotations

import re

from services.llm_providers.studio_http import request_problem


def single_output(model: str) -> bool:
    """These models reject the sequential flag even when its value is 'disabled'."""
    return model.lower().startswith(("doubao-seedream-5-5-", "doubao-seedream-5-0-pro-",
                                     "doubao-seedream-5-0-flash-"))


def reference_limit(model: str, *, needs_tail: bool) -> int:
    # The first frame occupies one input slot for a subsequent last-frame request.
    return (10 if single_output(model) else 14) - int(needs_tail)


def check_references(model: str, count: int, *, needs_tail: bool) -> None:
    limit = reference_limit(model, needs_tail=needs_tail)
    if single_output(model) and count > limit:
        reserved = "（生成尾帧要为首帧留 1 个位置）" if needs_tail else ""
        raise ValueError(f"当前模型最多可用 {limit} 张基准图{reserved}，已绑定 {count} 张，请减少参考图片。")


def image_size(model: str, size: str, ratio: str | None) -> str:
    if ratio and size == "2K":
        if single_output(model):
            return {"9:16": "1584x2816", "16:9": "2816x1584", "1:1": "2048x2048"}[ratio]
        if model.startswith(("doubao-seedream-4-", "doubao-seedream-5-")):
            return {"9:16": "1440x2560", "16:9": "2560x1440", "1:1": "2048x2048"}[ratio]
    return size


_PARAMS = {
    "sequential_image_generation_options": "该模型可能不支持组图，请使用逐张生成。",
    "sequential_image_generation": "该模型可能不支持组图，请使用逐张生成。",
    "optimize_prompt_options": "请检查提示词优化模式是否受该模型支持。",
    "response_format": "请核对图片返回方式。",
    "output_format": "请核对输出文件格式。",
    "size": "请检查分辨率、总像素和宽高比。",
    "image": "请检查参考图的数量、尺寸和格式。",
    "model": "请核对完整模型 ID、接入点和开通状态。",
    "prompt": "请检查画面提示词是否为空或过长。",
    "watermark": "请检查水印开关。",
    "n": "请检查该模型是否支持指定输出张数。",
}
_CODES = {
    "InvalidParameter": "请求中的参数不符合当前模型要求。",
    "MissingParameter": "请求缺少必填参数。",
    "InvalidArgumentError": "请求参数格式不正确。",
    "InvalidImageURL": "请检查参考图片的格式与可访问性。",
    "ModelNotOpen": "请在方舟控制台开通该模型。",
    "InvalidEndpoint": "请检查接入点是否已启用。",
    "InvalidEndpointOrModel": "请核对模型 ID、接入点和调用权限。",
    "SensitiveContentDetected": "内容未通过供应商审核，请核对输入内容。",
    "InputTextSensitiveContentDetected": "输入文字未通过供应商审核，请核对提示词。",
    "InputImageSensitiveContentDetected": "输入图片未通过供应商审核，请核对参考图。",
    "OutputImageSensitiveContentDetected": "输出图片未通过供应商审核，请核对供应商记录。",
}


def image_problem(status: int, error: object, request_id: object = None) -> str:
    """Never interpolate upstream free text, prompts, URLs or arbitrary error fields."""
    fields = error if isinstance(error, dict) else {}
    code = str(fields.get("code") or "").partition(".")[0]
    param = str(fields.get("param") or "").partition(".")[0].partition("[")[0]
    message = str(fields.get("message") or "")[:2048]
    if param not in _PARAMS:
        # Some Ark errors identify the unsupported field only in the message.
        param = next((p for p in _PARAMS if re.search(
            rf"(?i)(?:parameter\s+[`'\"]?|[`'\"]){p}(?=[.`'\"\s]|$)", message)), "")
    parts = []
    if code in _CODES:
        parts.append(code)
    if param in _PARAMS:
        parts.append("参数 " + param)
    if parts:
        label = f"HTTP {status} · " if status != 200 else ""
        hint = _PARAMS.get(param) or _CODES[code]
        result = f"生图请求失败（{label}{' · '.join(parts)}）。{hint}"
    elif status == 200:
        result = "图片服务未返回可用图片，请核对供应商记录。"
    else:
        result = request_problem(status, "生图请求")
    # Only Ark-style tracking IDs are useful to support. Never echo the message.
    if not request_id:
        match = re.search(r"(?i)request id:\s*([a-z0-9-]+)", message)
        request_id = match[1] if match else None
    if isinstance(request_id, str) and re.fullmatch(r"[0-9]{8,32}[a-zA-Z0-9-]{8,64}", request_id):
        result += " 请求 ID " + request_id
    return result
