"""Checks for text generation safeguards."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from graphs.nodes.outline_gen_node import _ensure_complete_text  # noqa: E402


class TextGenerationNodeTests(unittest.TestCase):
    def test_raises_when_text_ends_without_completion_punctuation(self) -> None:
        with self.assertRaisesRegex(ValueError, "疑似未完成"):
            _ensure_complete_text("温柔旁白：总有人间一两风，填", finish_reason=None, stage_name="story_gen", artifact_name="完整故事")

    def test_raises_when_provider_reports_length_truncation(self) -> None:
        with self.assertRaisesRegex(ValueError, "输出上限截断"):
            _ensure_complete_text("完整句子。", finish_reason="length", stage_name="story_gen", artifact_name="完整故事")

    def test_accepts_complete_text(self) -> None:
        _ensure_complete_text("镜头收束在城市夜景中，旁白：晚风正好，灯火也正好。", finish_reason="stop", stage_name="story_gen", artifact_name="完整故事")

    def test_accepts_outline_style_text_without_sentence_punctuation(self) -> None:
        _ensure_complete_text("主题：城市夜归人的温暖瞬间\n视觉风格：清新自然", finish_reason=None, stage_name="outline_gen", artifact_name="大纲")


if __name__ == "__main__":
    unittest.main()
