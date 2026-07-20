"""Unit checks for media request shaping."""
from __future__ import annotations

import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.media import MediaService, _extract_image_b64, _extract_image_url  # noqa: E402


class MediaServiceTests(unittest.TestCase):
    def test_mock_media_keeps_artifacts_in_memory(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            service = MediaService()
            service.settings = service.settings.model_copy(update={"provider": "mock", "output_dir": output_dir})
            service.output_dir = output_dir

            image = service.generate_reference_image_artifact(
                scene_index=1,
                prompt="test prompt",
                image_type="first_frame",
            )
            video = service.generate_video(
                scene_index=1,
                description="test prompt",
                duration=3,
                reference_urls=[image.url],
            )
            final_video_url = service.integrate_video(video_segments=[video], storyboard=[])
            asset_library = service.save_asset_library(payload={"items": []})

            self.assertTrue(image.url.startswith("mock://reference_images/"))
            self.assertTrue(video["video_url"].startswith("mock://video_segments/"))
            self.assertTrue(final_video_url.startswith("mock://final_videos/"))
            self.assertTrue(asset_library["url"].startswith("mock://asset_library/"))
            self.assertEqual(list(output_dir.iterdir()), [])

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

    def test_extract_image_url_from_openai_compatible_shape(self) -> None:
        self.assertEqual(
            _extract_image_url({"data": [{"url": "https://example.com/image.png"}]}),
            "https://example.com/image.png",
        )

    def test_extract_image_b64_from_openai_compatible_shape(self) -> None:
        self.assertEqual(_extract_image_b64({"data": [{"b64_json": "abc"}]}), "abc")

    def test_volcengine_reference_image_returns_real_url(self) -> None:
        service = MediaService()
        service.settings = service.settings.model_copy(update={"provider": "volcengine"})
        service.video_settings = service.video_settings.model_copy(update={"api_key": "test-key"})
        service.image_settings = service.image_settings.model_copy(update={"save_remote": False})

        with patch.object(
            service,
            "_requests_generate_image",
            return_value={"data": [{"url": "https://example.com/generated.png"}]},
        ), patch.object(service, "_write_json", return_value="file:///metadata.json") as write_json:
            image_url = service.generate_reference_image(
                scene_index=1,
                prompt="test prompt",
                image_type="first_frame",
            )

        self.assertEqual(image_url, "https://example.com/generated.png")
        self.assertEqual(write_json.call_args.args[2]["kind"], "volcengine_reference_image")

    def test_artifact_url_uploads_real_media_to_oss(self) -> None:
        service = MediaService()
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            source = output_dir / "reference_images" / "scene_1.png"
            source.parent.mkdir()
            source.write_bytes(b"image")
            service.output_dir = output_dir
            object_storage = Mock(oss_enabled=True, upload_file=Mock(return_value="https://cdn.example.com/scene_1.png"))

            with patch("services.media.get_object_storage_service", return_value=object_storage):
                url = service._artifact_url(source)

        self.assertEqual(url, "https://cdn.example.com/scene_1.png")
        object_storage.upload_file.assert_called_once_with(
            source,
            key="media/reference_images/scene_1.png",
        )

    def test_seedream_payload_supports_reference_images_and_sequence(self) -> None:
        service = MediaService()

        payload = service._build_seedream_image_payload(
            prompt="生成两张连续分镜",
            reference_urls=["https://example.com/a.png", "data:image/png;base64,abc"],
            sequential=True,
            max_images=2,
        )

        self.assertEqual(payload["response_format"], "url")
        self.assertEqual(payload["output_format"], "jpeg")
        self.assertEqual(payload["image"], ["https://example.com/a.png", "data:image/png;base64,abc"])
        self.assertEqual(payload["sequential_image_generation"], "auto")
        self.assertEqual(payload["sequential_image_generation_options"], {"max_images": 2})
        self.assertEqual(payload["optimize_prompt_options"], {"mode": "standard"})

    def test_reference_image_pair_limits_inputs_and_uses_sequential_generation(self) -> None:
        service = MediaService()
        service.settings = service.settings.model_copy(update={"provider": "volcengine"})
        service.video_settings = service.video_settings.model_copy(update={"api_key": "test-key"})
        service.image_settings = service.image_settings.model_copy(update={"save_remote": False})
        refs = [f"https://example.com/ref-{index}.png" for index in range(20)]

        with patch.object(
            service,
            "_requests_generate_image",
            return_value={
                "data": [
                    {"url": "https://example.com/first.png", "size": "1600x2848"},
                    {"url": "https://example.com/last.png", "size": "1600x2848"},
                ]
            },
        ) as request, patch.object(service, "_write_json", return_value="file:///metadata.json"):
            first, last = service.generate_reference_image_pair(
                scene_index=1,
                pair_prompt="pair",
                first_frame_prompt="first",
                last_frame_prompt="last",
                reference_urls=refs,
            )

        self.assertEqual(first.url, "https://example.com/first.png")
        self.assertEqual(last.url, "https://example.com/last.png")
        payload = request.call_args.args[0]
        self.assertEqual(len(payload["image"]), 13)
        self.assertEqual(payload["sequential_image_generation"], "auto")
        self.assertEqual(payload["sequential_image_generation_options"]["max_images"], 2)

    def test_reference_image_pair_falls_back_when_sequence_returns_one_image(self) -> None:
        service = MediaService()
        service.settings = service.settings.model_copy(update={"provider": "volcengine"})
        service.video_settings = service.video_settings.model_copy(update={"api_key": "test-key"})
        service.image_settings = service.image_settings.model_copy(update={"save_remote": False})

        with patch.object(
            service,
            "_requests_generate_image",
            side_effect=[
                {"data": [{"url": "https://example.com/first.png", "size": "1600x2848"}]},
                {"data": [{"url": "https://example.com/last.png", "size": "1600x2848"}]},
            ],
        ) as request, patch.object(service, "_write_json", return_value="file:///metadata.json"):
            first, last = service.generate_reference_image_pair(
                scene_index=1,
                pair_prompt="pair",
                first_frame_prompt="first",
                last_frame_prompt="last",
                reference_urls=["https://example.com/ref.png"],
            )

        self.assertEqual(first.url, "https://example.com/first.png")
        self.assertEqual(last.url, "https://example.com/last.png")
        fallback_payload = request.call_args_list[1].args[0]
        self.assertNotIn("sequential_image_generation", fallback_payload)
        self.assertEqual(
            fallback_payload["image"],
            ["https://example.com/first.png", "https://example.com/ref.png"],
        )


if __name__ == "__main__":
    unittest.main()
