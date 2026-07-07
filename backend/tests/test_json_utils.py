"""Unit checks for JSON response parsing."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.json_utils import extract_finish_reason, extract_response_text, parse_json_strict, parse_json_value  # noqa: E402


class ParseJsonValueTests(unittest.TestCase):
    def test_parses_plain_json(self) -> None:
        self.assertEqual(parse_json_value('{"ok": true}', {}), {"ok": True})

    def test_extracts_json_from_text(self) -> None:
        text = '模型输出如下:\n```json\n{"items": [1, 2, 3]}\n```'
        self.assertEqual(parse_json_value(text, {}), {"items": [1, 2, 3]})

    def test_returns_default_when_missing_json(self) -> None:
        fallback = {"fallback": True}
        self.assertIs(parse_json_value("没有结构化内容", fallback), fallback)

    def test_strict_parses_plain_json(self) -> None:
        self.assertEqual(parse_json_strict('[{"ok": true}]'), [{"ok": True}])

    def test_strict_parses_fenced_json(self) -> None:
        text = '模型输出如下:\n```json\n{"items": [1, 2, 3]}\n```'
        self.assertEqual(parse_json_strict(text), {"items": [1, 2, 3]})

    def test_strict_parses_embedded_json_array(self) -> None:
        text = "前置说明\n[{\"scene_index\": 1}]\n后置说明"
        self.assertEqual(parse_json_strict(text), [{"scene_index": 1}])

    def test_strict_raises_when_missing_json(self) -> None:
        with self.assertRaises(ValueError):
            parse_json_strict("没有结构化内容")

    def test_strict_raises_on_partial_json(self) -> None:
        with self.assertRaises(ValueError):
            parse_json_strict('{"items": [1, 2,')

    def test_extracts_text_from_openai_chat_completion_shape(self) -> None:
        response = {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}]}
        self.assertEqual(extract_response_text(response), "hello")

    def test_extracts_text_from_responses_content_blocks(self) -> None:
        response = {"output": [{"content": [{"type": "output_text", "text": "hello"}]}]}
        self.assertEqual(extract_response_text(response), "hello")

    def test_extracts_responses_incomplete_reason(self) -> None:
        response = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}
        self.assertEqual(extract_finish_reason(response), "max_output_tokens")

    def test_extracts_nested_responses_incomplete_reason(self) -> None:
        response = {"output": [{"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}]}
        self.assertEqual(extract_finish_reason(response), "max_output_tokens")


if __name__ == "__main__":
    unittest.main()
