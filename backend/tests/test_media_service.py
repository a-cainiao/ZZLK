"""Unit checks for media request shaping."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.media import MediaService  # noqa: E402


class MediaServiceTests(unittest.TestCase):
    def test_first_last_frame_content_filters_local_mock_artifacts(self) -> None:
        service = MediaService()
        service.video_settings = service.video_settings.model_copy(update={"generation_mode": "first_last_frame"})

        content = service._build_seedance_content(
            prompt="test prompt",
            first_frame_url="file:///tmp/mock_reference.json",
            reference_urls=[
                "https://example.com/first.png",
                "asset://asset-123",
                "https://example.com/first.png",
            ],
        )

        self.assertEqual(content[0], {"type": "text", "text": "test prompt"})
        self.assertEqual(content[1]["role"], "first_frame")
        self.assertEqual(content[1]["image_url"]["url"], "https://example.com/first.png")
        self.assertEqual(content[2]["role"], "last_frame")
        self.assertEqual(content[2]["image_url"]["url"], "asset://asset-123")
        self.assertEqual(len(content), 3)

    def test_reference_image_content_limits_to_nine_images(self) -> None:
        service = MediaService()
        service.video_settings = service.video_settings.model_copy(update={"generation_mode": "reference_image"})

        content = service._build_seedance_content(
            prompt="test prompt",
            first_frame_url=None,
            reference_urls=[f"https://example.com/{index}.png" for index in range(12)],
        )

        self.assertEqual(len(content), 10)
        self.assertTrue(all(item["role"] == "reference_image" for item in content[1:]))
        self.assertEqual(content[-1]["image_url"]["url"], "https://example.com/8.png")


if __name__ == "__main__":
    unittest.main()
