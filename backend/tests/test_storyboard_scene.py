"""Checks for storyboard scene schema compatibility."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from graphs.state import StoryboardScene  # noqa: E402


class StoryboardSceneTests(unittest.TestCase):
    def test_post_production_notes_are_preserved(self) -> None:
        scene = StoryboardScene(
            scene_index=1,
            description="村民将西瓜装入周转筐。",
            caption="地头价以实际发布为准",
            post_production_notes="在底部安全区后期叠加价格贴纸。",
        )

        self.assertEqual(scene.post_production_notes, "在底部安全区后期叠加价格贴纸。")
        self.assertEqual(scene.model_dump()["post_production_notes"], "在底部安全区后期叠加价格贴纸。")


if __name__ == "__main__":
    unittest.main()
