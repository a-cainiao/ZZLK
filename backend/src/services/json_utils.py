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


def to_plain_data(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return to_plain_data(value.model_dump())
    if isinstance(value, dict):
        return {key: to_plain_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [to_plain_data(item) for item in value]
    return value
