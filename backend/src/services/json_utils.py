"""Helpers for extracting structured JSON from LLM responses."""
from __future__ import annotations

import json
import re
from typing import Any


def parse_json_value(text: str, default: Any) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
    if not match:
        return default

    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return default


def parse_json_strict(text: str) -> Any:
    if not text or not text.strip():
        raise ValueError("empty LLM response")

    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    fenced_blocks = re.findall(r"```(?:json|JSON)?\s*(.*?)```", stripped, flags=re.DOTALL)
    for block in fenced_blocks:
        try:
            return json.loads(block.strip())
        except json.JSONDecodeError:
            candidate = _parse_first_json_candidate(block)
            if candidate is not _MISSING:
                return candidate

    candidate = _parse_first_json_candidate(stripped)
    if candidate is not _MISSING:
        return candidate

    raise ValueError("no valid JSON object or array found in LLM response")


_MISSING = object()


def _parse_first_json_candidate(text: str) -> Any:
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char not in "{[":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
            return value
        except json.JSONDecodeError:
            continue
    return _MISSING


def to_plain_data(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return to_plain_data(value.model_dump())
    if hasattr(value, "to_dict"):
        return to_plain_data(value.to_dict())
    if isinstance(value, dict):
        return {key: to_plain_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_plain_data(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "__dict__"):
        return {
            key: to_plain_data(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return value


def extract_response_text(value: Any) -> str:
    data = to_plain_data(value)
    parts = _collect_text_parts(data)
    return "\n".join(part for part in parts if part).strip()


def extract_usage(value: Any) -> dict[str, Any] | None:
    data = to_plain_data(value)
    if isinstance(data, dict):
        usage = data.get("usage")
        return usage if isinstance(usage, dict) else None
    return None


def extract_finish_reason(value: Any) -> str | None:
    data = to_plain_data(value)
    if not isinstance(data, dict):
        return None
    finish_reason = data.get("finish_reason")
    if isinstance(finish_reason, str):
        return finish_reason
    incomplete_reason = _extract_incomplete_reason(data)
    if incomplete_reason:
        return incomplete_reason
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict) and isinstance(first.get("finish_reason"), str):
            return first["finish_reason"]
    output = data.get("output")
    if isinstance(output, list) and output:
        first = output[0]
        if isinstance(first, dict) and isinstance(first.get("finish_reason"), str):
            return first["finish_reason"]
        for item in output:
            if isinstance(item, dict):
                incomplete_reason = _extract_incomplete_reason(item)
                if incomplete_reason:
                    return incomplete_reason
    return None


def _extract_incomplete_reason(data: dict[str, Any]) -> str | None:
    details = data.get("incomplete_details")
    if isinstance(details, dict) and isinstance(details.get("reason"), str):
        return details["reason"]
    status = data.get("status")
    if status == "incomplete":
        return "incomplete"
    return None


def _collect_text_parts(value: Any) -> list[str]:
    parts: list[str] = []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        for item in value:
            parts.extend(_collect_text_parts(item))
        return parts
    if not isinstance(value, dict):
        return parts

    for key in ("output_text", "text"):
        item = value.get(key)
        if isinstance(item, str) and item:
            parts.append(item)

    content = value.get("content")
    if isinstance(content, str) and content:
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                item_type = item.get("type")
                item_text = item.get("text") or item.get("content")
                if item_type in {None, "output_text", "text"} and isinstance(item_text, str) and item_text:
                    parts.append(item_text)

    output = value.get("output")
    if isinstance(output, list):
        for item in output:
            parts.extend(_collect_text_parts(item))

    choices = value.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if isinstance(choice, dict):
                parts.extend(_collect_text_parts(choice.get("message")))

    message = value.get("message")
    if isinstance(message, dict):
        parts.extend(_collect_text_parts(message))

    return parts
