"""A single HTTP transport for interactive model profiles and the one-shot test."""
from __future__ import annotations

import re

import requests

from services.json_utils import extract_finish_reason, extract_response_text, extract_usage
from services.llm_providers.base import BaseLLMProvider
from services.llm_types import LLMRawResult


def request_problem(status: int, label: str) -> str:
    # No provider response body, URL or exception text is safe to show in a project log.
    hint = {
        400: "请检查模型 ID、接口兼容性及输入格式",
        401: "请检查密钥和所属区域",
        402: "请检查账户余额",
        403: "请检查模型调用权限和所属区域",
        404: "请检查模型 ID 或接入点",
        413: "请求过大，请缩短输入或减少参考图",
        429: "请检查额度或稍后重试",
    }.get(status, "请核对供应商记录，系统不会自动重试")
    return f"{label}失败（HTTP {status}）。{hint}。"


class StudioHTTPProvider(BaseLLMProvider):
    """Send once, with no SDK retries, fallback submits or redirected credentials."""

    def invoke(self, *, system_prompt: str, user_prompt: str, purpose: str) -> LLMRawResult:
        cfg = self.settings
        sample = purpose == "studio_connection"
        label = "文本测试" if sample else "文本调用"
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        limit = 96 if sample else cfg.max_tokens
        payload = {"model": cfg.model}
        if cfg.provider == "volcengine":
            endpoint = "/responses"
            payload["input"] = [
                {"role": m["role"], "content": [{"type": "input_text", "text": m["content"]}]}
                for m in messages
            ]
            if limit:
                payload["max_output_tokens"] = limit
            if sample:
                payload["thinking"] = {"type": "disabled"}
        else:
            endpoint = "/chat/completions"
            payload["messages"] = messages
            if limit:
                payload["max_completion_tokens" if cfg.provider == "openai" else "max_tokens"] = limit
            # These Qwen families default to reasoning. In non-streaming mode it
            # can consume the entire short probe or require a streaming client.
            if cfg.provider == "dashscope" and re.fullmatch(
                r"qwen3\.(?:[567]-(?:plus|flash)|8-flash)(?:-\d{4}-\d{2}-\d{2})?", cfg.model.lower()
            ):
                payload["enable_thinking"] = False
        try:
            response = requests.post(
                str(cfg.base_url).rstrip("/") + endpoint,
                headers={"Authorization": "Bearer " + str(cfg.api_key)},
                json=payload, timeout=(5, 40) if sample else (10, 180), allow_redirects=False,
            )
        except requests.RequestException:
            raise ValueError("请求未能确认，可能已提交。请核对供应商记录，系统不会自动重试。") from None
        if response.status_code != 200:
            raise ValueError(request_problem(response.status_code, label))
        try:
            data = response.json()
        except ValueError:
            raise ValueError("未能解析模型回复，请先核对供应商记录。") from None
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError("服务未返回有效的文本结果，请核对模型配置。")
        text = extract_response_text(data)
        if not text:
            raise ValueError("未收到文本，模型可能在达到 96 个输出 token 上限前未完成回复。" if sample else
                             "模型没有返回正文，请检查模型类型与输出上限。")
        if not sample and cfg.api_key and cfg.api_key in text:
            raise ValueError("返回内容疑似包含密钥，已阻止写入项目。")
        return LLMRawResult(
            text=text, provider=cfg.provider, model=cfg.model,
            usage=extract_usage(data), finish_reason=extract_finish_reason(data),
            metadata={"purpose": purpose, "client": "studio-http"},
        )
