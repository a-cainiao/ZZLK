"""Unit checks for JSON response parsing."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.json_utils import parse_json_value  # noqa: E402


class ParseJsonValueTests(unittest.TestCase):
    def test_parses_plain_json(self) -> None:
        self.assertEqual(parse_json_value('{"ok": true}', {}), {"ok": True})

    def test_extracts_json_from_text(self) -> None:
        text = '模型输出如下:\n```json\n{"items": [1, 2, 3]}\n```'
        self.assertEqual(parse_json_value(text, {}), {"items": [1, 2, 3]})

    def test_returns_default_when_missing_json(self) -> None:
        fallback = {"fallback": True}
        self.assertIs(parse_json_value("没有结构化内容", fallback), fallback)


if __name__ == "__main__":
    unittest.main()
