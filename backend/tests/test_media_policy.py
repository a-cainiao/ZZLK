"""No live providers. Verify shot scope and the budget at the HTTP boundary."""
from __future__ import annotations

import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from graphs.loop_graph_retry import RetryLoopState, generate_videos_in_retry_node
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.video_integration_node import video_integration_node
from graphs.stages import call_retry_loop_node
from graphs.state import GlobalState, QualityReport, ReferenceImageSet, StoryboardScene, VideoSegment
from services.media import MediaService, get_media_service
from services.media_policy import MediaBudget, MediaPolicyError, current_media_session, media_session
from settings import AppSettings


class MediaPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = AppSettings()
        self.enterContext(patch("services.media.get_settings", return_value=self.config))
        self.post = self.enterContext(patch("requests.post"))
        self.enterContext(patch.dict(os.environ, {"MEDIA_ALLOW_REAL_IMAGES": "", "MEDIA_ALLOW_REAL_VIDEO": ""}))

    def test_nominally_live_settings_cannot_escape_nested_preview(self):
        self.config.media.provider = "volcengine"
        with media_session(frame_mode="first_frame_only") as parent:
            with media_session(mock=False) as child:
                self.assertIs(parent.budget, child.budget)
                self.assertEqual(get_media_service(planned_videos=10).settings.provider, "mock")
            self.assertEqual(get_media_service().image_settings.reference_frame_mode, "first_frame_only")
        self.assertIsNone(current_media_session())
        with self.assertRaises(ValueError):
            with media_session(frame_mode="unknown"):
                self.fail("unsupported frame mode")
        self.post.assert_not_called()

    def test_real_create_requests_disabled_by_default(self):
        service = MediaService()
        with self.assertRaises(MediaPolicyError):
            service._requests_generate_image({"n": 1})
        with self.assertRaises(MediaPolicyError):
            service._ark_create_task({})
        self.post.assert_not_called()

    def test_batch_over_budget_fails_before_the_first_request(self):
        self.config.media.provider = "volcengine"
        with patch.dict(os.environ, MEDIA_ALLOW_REAL_IMAGES="true", MEDIA_MAX_REAL_IMAGES="2"):
            with self.assertRaisesRegex(MediaPolicyError, "预算不足"):
                get_media_service(planned_images=3)
            with self.assertRaisesRegex(MediaPolicyError, "已禁止"):
                get_media_service(planned_videos=1)
        self.post.assert_not_called()

    def test_pair_reserves_two_even_when_only_one_is_returned(self):
        self.config.video.api_key = "unit-test"
        self.config.image.save_remote = False
        self.post.return_value.json.return_value = {"data": [{"url": "https://example.invalid/first.jpg"}]}
        with patch.dict(os.environ, MEDIA_ALLOW_REAL_IMAGES="true", MEDIA_MAX_REAL_IMAGES="2"), media_session(
            mock=False
        ), patch.object(MediaService, "_write_json", return_value="mock://meta"):
            service = MediaService()
            service.settings = service.settings.model_copy(update={"provider": "volcengine"})
            with self.assertRaisesRegex(MediaPolicyError, "预算不足"):
                service.generate_reference_image_pair(
                    scene_index=1, pair_prompt="pair", first_frame_prompt="first", last_frame_prompt="last"
                )
            with self.assertRaises(MediaPolicyError):
                MediaService()._requests_generate_image({"n": 1})
        self.post.assert_called_once()

    def test_creation_timeout_cannot_repeat_or_refund_the_request(self):
        with patch.dict(os.environ, MEDIA_ALLOW_REAL_VIDEO="true", MEDIA_MAX_REAL_VIDEOS="1"):
            service = MediaService()
            self.post.side_effect = TimeoutError("simulated")
            with self.assertRaises(TimeoutError):
                service._ark_create_task({})
            with self.assertRaises(MediaPolicyError):
                service._ark_create_task({})
        self.post.assert_called_once()
        self.assertFalse(self.post.call_args.kwargs["allow_redirects"])

    def test_parallel_reservations_never_exceed_budget(self):
        budget = MediaBudget()

        def reserve(_):
            try:
                budget.check("image", 1, reserve=True)
                return 1
            except MediaPolicyError:
                return 0

        with patch.dict(os.environ, MEDIA_ALLOW_REAL_IMAGES="true", MEDIA_MAX_REAL_IMAGES="2"):
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(sum(pool.map(reserve, range(20))), 2)

    def test_explicit_frames_do_not_use_matched_assets_as_last_frame(self):
        service = MediaService()
        inputs = dict(prompt="demo", first_frame_url="asset://first", reference_urls=["asset://actor"])
        content = service._build_seedance_content(**inputs, last_frame_url="asset://last")
        self.assertEqual([item["image_url"]["url"] for item in content[1:]], ["asset://first", "asset://last"])
        self.assertEqual(len(service._build_seedance_content(**inputs, last_frame_url=None)), 2)


class ShotScopeTests(unittest.TestCase):
    def setUp(self):
        self.config = AppSettings()
        self.config.workflow.parallel_video_workers = 1
        for module in ("services.media", "graphs.loop_graph_retry", "graphs.nodes.generate_ref_images_node",
                       "graphs.nodes.video_integration_node"):
            self.enterContext(patch(f"{module}.get_settings", return_value=self.config))
        self.enterContext(media_session(frame_mode="first_frame_only"))
        self.state = GlobalState(
            user_request="test",
            storyboard=[StoryboardScene(scene_index=i, description=f"scene {i}") for i in (1, 2, 3)],
            target_scene_indexes=[2],
        )
        self.old = VideoSegment(scene_index=1, description="old", video_url="mock://old")

    def test_first_run_only_creates_selected_frame_and_keeps_old_frames(self):
        old = ReferenceImageSet(scene_index=1, first_frame_url="mock://old")
        self.state.reference_images = [old]
        images = generate_ref_images_node(self.state)["reference_images"]
        self.assertEqual([item.scene_index for item in images], [1, 2])
        self.assertEqual(images[0], old)
        self.assertTrue(images[1].first_frame_url.startswith("mock://"))
        self.assertIsNone(images[1].last_frame_url)

    def test_invalid_scope_stops_before_any_request(self):
        self.state.target_scene_indexes = [1, 99]
        with patch("graphs.nodes.generate_ref_images_node.get_media_service") as service:
            with self.assertRaisesRegex(ValueError, "不存在"):
                generate_ref_images_node(self.state)
            service.assert_not_called()

    def test_retry_only_touches_failed_targets_and_preserves_existing_segments(self):
        state = RetryLoopState(
            storyboard=self.state.storyboard,
            target_scene_indexes=[2, 3],
            retry_count=1,
            quality_report=QualityReport(failed_scene_indexes=[1, 2]),
            video_segments=[self.old],
            reference_images=[ReferenceImageSet(scene_index=2, first_frame_url="mock://first", last_frame_url="mock://last")],
        )
        with patch.object(MediaService, "generate_video", return_value={"video_url": "mock://retry"}) as submit:
            segments = generate_videos_in_retry_node(state)["video_segments"]
        submit.assert_called_once()
        self.assertEqual(submit.call_args.kwargs["scene_index"], 2)
        self.assertEqual(submit.call_args.kwargs["first_frame_url"], "mock://first")
        self.assertEqual(submit.call_args.kwargs["last_frame_url"], "mock://last")
        self.assertEqual([item.video_url for item in segments], ["mock://old", "mock://retry"])

    def test_subgraph_carries_old_segments_and_skips_unselected_missing_shots(self):
        self.state.video_segments = [self.old]
        with patch("graphs.loop_graph_retry.get_llm_service") as llm, patch.object(
            MediaService, "generate_video", return_value={"video_url": "mock://selected"}
        ) as submit:
            llm.return_value.invoke_model.return_value = QualityReport(overall_score=1, is_passed=True)
            result = call_retry_loop_node(self.state)
        submit.assert_called_once()
        self.assertEqual(submit.call_args.kwargs["scene_index"], 2)
        self.assertEqual([item.video_url for item in result["video_segments"]], ["mock://old", "mock://selected"])
        self.assertTrue(result["is_quality_passed"])

    def test_integration_requires_passed_quality_and_complete_shots(self):
        self.state.video_segments = [self.old]
        with patch("graphs.nodes.video_integration_node.get_media_service") as service:
            with self.assertRaisesRegex(RuntimeError, "质检"):
                video_integration_node(self.state)
            self.state.quality_report = QualityReport(overall_score=1, is_passed=True)
            with self.assertRaisesRegex(RuntimeError, "完整分镜"):
                video_integration_node(self.state)
            service.assert_not_called()


if __name__ == "__main__":
    unittest.main()
