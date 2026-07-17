"""Checks for human-readable workflow log labels."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from workflow_labels import purpose_label, stage_label  # noqa: E402


class WorkflowLabelTests(unittest.TestCase):
    def test_known_stage_and_purpose_have_chinese_labels(self) -> None:
        self.assertEqual(stage_label("storyboard"), "分镜脚本")
        self.assertEqual(purpose_label("storyboard"), "分镜脚本")

    def test_unknown_values_remain_visible(self) -> None:
        self.assertEqual(stage_label("custom_stage"), "custom_stage")
        self.assertEqual(purpose_label("custom_purpose"), "custom_purpose")


if __name__ == "__main__":
    unittest.main()
