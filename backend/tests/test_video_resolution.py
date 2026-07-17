"""Checks that configured video resolution stays consistent across the workflow."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from graphs.graph import init_workflow_node  # noqa: E402
from graphs.loop_graph_retry import _compose_seedance_video_prompt  # noqa: E402
from graphs.state import GlobalState, ProductionPlan, StoryboardScene  # noqa: E402


class VideoResolutionTests(unittest.TestCase):
    def test_init_uses_configured_resolution_for_prompt_context(self) -> None:
        state = GlobalState(user_request="测试", production_plan=ProductionPlan(resolution="1080p"))
        settings = SimpleNamespace(
            video=SimpleNamespace(resolution="480p"),
            workflow=SimpleNamespace(max_retries=3),
        )
        assets = SimpleNamespace(load_assets=lambda **_: [])

        with patch("graphs.graph.get_settings", return_value=settings), patch(
            "graphs.graph.get_asset_library_service", return_value=assets
        ):
            update = init_workflow_node(state)

        self.assertEqual(update["production_plan"].resolution, "480p")

    def test_video_prompt_includes_configured_resolution_for_both_prompt_paths(self) -> None:
        plan = ProductionPlan(resolution="480p")
        base_scene = StoryboardScene(scene_index=1, description="产品特写")
        direct_scene = StoryboardScene(scene_index=2, description="产品特写", seedance_prompt="产品缓慢旋转")

        for scene in [base_scene, direct_scene]:
            prompt = _compose_seedance_video_prompt(
                scene=scene,
                requirements=[],
                production_plan=plan,
                common_requirements=[],
                scene_feedback="",
            )
            self.assertIn("输出分辨率：480p。", prompt)


if __name__ == "__main__":
    unittest.main()
