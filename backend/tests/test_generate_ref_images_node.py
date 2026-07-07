"""Unit checks for reference image node output metadata."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from graphs.nodes.generate_ref_images_node import generate_ref_images_node  # noqa: E402
from graphs.state import GlobalState, StoryboardScene  # noqa: E402
from services.media import ReferenceImageArtifact  # noqa: E402


class FakeMediaService:
    def generate_reference_image_pair(self, **kwargs):
        return (
            ReferenceImageArtifact(
                url="https://example.com/first.png",
                local_path="runtime/media/reference_images/run/first.png",
                metadata_url="file:///first_metadata.json",
                size="1600x2848",
            ),
            ReferenceImageArtifact(
                url="https://example.com/last.png",
                local_path="runtime/media/reference_images/run/last.png",
                metadata_url="file:///last_metadata.json",
                size="1600x2848",
            ),
        )

    def generate_reference_image_artifact(self, **kwargs):
        return ReferenceImageArtifact(url="https://example.com/first.png")


class GenerateRefImagesNodeTests(unittest.TestCase):
    def test_node_records_local_paths_and_generation_metadata(self) -> None:
        state = GlobalState(
            user_request="生成西瓜短视频",
            storyboard=[
                StoryboardScene(
                    scene_index=1,
                    description="西瓜特写",
                    ai_visual_prompt="红瓤西瓜特写",
                    first_frame_intent="同一块西瓜被手拿起前",
                    last_frame_intent="同一块西瓜被手拿起后",
                    motion_between_frames="手轻轻拿起西瓜",
                )
            ],
        )

        fake_settings = SimpleNamespace(
            image=SimpleNamespace(
                reference_frame_mode="first_last_frame",
                reference_pair_mode="sequential_pair",
            )
        )

        with patch("graphs.nodes.generate_ref_images_node.get_media_service", return_value=FakeMediaService()), patch(
            "graphs.nodes.generate_ref_images_node.get_settings",
            return_value=fake_settings,
        ):
            result = generate_ref_images_node(state)

        reference = result["reference_images"][0]
        self.assertEqual(reference.first_frame_url, "https://example.com/first.png")
        self.assertEqual(reference.last_frame_url, "https://example.com/last.png")
        self.assertEqual(reference.first_frame_local_path, "runtime/media/reference_images/run/first.png")
        self.assertEqual(reference.last_frame_local_path, "runtime/media/reference_images/run/last.png")
        self.assertEqual(reference.generation_metadata["reference_pair_mode"], "sequential_pair")
        self.assertEqual(reference.generation_metadata["first_frame"]["size"], "1600x2848")


if __name__ == "__main__":
    unittest.main()
