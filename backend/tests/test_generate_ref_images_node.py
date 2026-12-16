"""Unit checks for reference image node output metadata."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from graphs.nodes.generate_ref_images_node import generate_ref_images_node  # noqa: E402
from graphs.state import GlobalState, StoryboardScene  # noqa: E402
from services.media import MediaService, ReferenceImageArtifact  # noqa: E402
from services.media_policy import media_session  # noqa: E402
from services.studio_assets import AssetDraft, reference_path, update_cards  # noqa: E402


class FakeMediaService:
    image_settings = SimpleNamespace(reference_pair_mode="sequential_pair")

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
    @staticmethod
    def shared_image_state() -> GlobalState:
        return GlobalState(
            user_request="冲泡茶叶",
            storyboard=[StoryboardScene(scene_index=2, description="注水")],
            bound_references={2: [
                dict(asset_id="cup", type="object", name="玻璃杯", url="studio-reference://shared"),
                dict(asset_id="room", type="scene", name="背景", url="studio-reference://other"),
                dict(asset_id="leaf", type="object", name="茶叶", url="studio-reference://shared"),
            ]},
        )

    def test_pair_numbers_unique_inputs_and_retains_all_card_names(self):
        with media_session(mock=True), patch.object(
            MediaService, "generate_reference_image_artifact",
            side_effect=[ReferenceImageArtifact(url="mock://first"), ReferenceImageArtifact(url="mock://last")],
        ) as generate:
            reference, = generate_ref_images_node(self.shared_image_state())["reference_images"]
        first, last = [call.kwargs for call in generate.call_args_list]
        inputs = ["studio-reference://shared", "studio-reference://other"]
        self.assertEqual(first["reference_urls"], inputs)
        self.assertEqual(last["reference_urls"], ["mock://first", *inputs])
        self.assertEqual(reference.generation_metadata["asset_reference_count"], 2)
        self.assertEqual(len(reference.matched_assets), 3)
        self.assertEqual(reference.reference_urls, [*inputs, "mock://first", "mock://last"])
        prompts = reference.generation_metadata["prompts"]
        self.assertEqual((prompts["first_frame"], prompts["last_frame"]), (first["prompt"], last["prompt"]))
        for prompt in (first["prompt"], prompts["frame_pair"]):
            self.assertRegex(prompt, "参考图1：.*玻璃杯.*茶叶")
            self.assertIn("参考图2：背景", prompt)
            self.assertNotIn("参考图3", prompt)
        self.assertIn("参考图1：本镜首帧", last["prompt"])
        self.assertRegex(last["prompt"], "参考图2：.*玻璃杯.*茶叶")
        self.assertIn("参考图3：背景", last["prompt"])
        self.assertNotIn("参考图4", last["prompt"])

    def test_new_or_reused_first_frame_can_also_be_a_bound_image(self):
        for reuse in (False, True):
            with self.subTest(reuse=reuse):
                state = self.shared_image_state()
                first_url = "studio-reference://other"
                if reuse:
                    state.retained_first_frames[2] = first_url
                results = [] if reuse else [ReferenceImageArtifact(url=first_url)]
                results.append(ReferenceImageArtifact(url="mock://last"))
                with media_session(mock=True), patch.object(
                    MediaService, "generate_reference_image_artifact", side_effect=results,
                ) as generate:
                    reference, = generate_ref_images_node(state)["reference_images"]
                self.assertEqual(generate.call_count, 1 if reuse else 2)
                last = generate.call_args.kwargs
                self.assertEqual(last["reference_urls"], [first_url, "studio-reference://shared"])
                self.assertRegex(last["prompt"], "参考图1：本镜首帧.*背景")
                self.assertRegex(last["prompt"], "参考图2：.*玻璃杯.*茶叶")
                self.assertNotIn("参考图3", last["prompt"])
                self.assertEqual(reference.reference_urls.count(first_url), 1)

    def test_locked_card_limit_counts_distinct_images_per_shot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = {"id": "a" * 32, "settings": {"scene_count": 2}}
            refs = [{"key": f"{i:064x}.jpg"} for i in range(14)]
            for ref in refs:
                path = reference_path(root, state["id"], ref["key"])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

            def lock(name, images, shot=1):
                card = AssetDraft(kind="object", name=name, locked=True, references=images, scene_indexes=[shot])
                return update_cards(state, card, root)

            lock("玻璃杯", refs[:6])
            lock("茶叶", refs[6:12])
            self.assertEqual(lock("茶壶", [refs[0], refs[12]]), [1])
            with self.assertRaisesRegex(ValueError, "第 1 镜基准图超过 13 张"):
                lock("茶盘", [refs[13]])
            self.assertEqual(lock("茶盘", [refs[13]], shot=2), [2])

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
