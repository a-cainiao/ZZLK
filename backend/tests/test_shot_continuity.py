"""Read-only continuity checks use local metadata, without dispatching media."""
from __future__ import annotations

import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from graphs.studio import Plan, Settings
from services.shot_design import coverage_warnings, planned_frames


A = "a" * 64 + ".png"
B = "b" * 64 + ".png"


def card(name, key, shots, kind="object", locked=True):
    return dict(id=name + key[:1], name=name, kind=kind, version=1, locked=locked,
                scene_indexes=shots, references=[dict(key=key)])


class ShotContinuityTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(scene_count=3)
        self.outputs = dict(
            key_elements=[dict(type="object", name="茶杯"), dict(type="object", name="茶叶"),
                          dict(type="role", name="茶人"), dict(type="scene", name="茶室")],
            storyboard=[dict(scene_index=i, element_ids=["object_1", "object_2", "scene_4"] +
                             (["role_3"] if i != 2 else [])) for i in (1, 2, 3)],
        )
        self.state = dict(settings=self.settings.model_dump(), valid={"storyboard": [1, 2, 3]},
                          outputs=self.outputs, assets=[])

    def preview(self, **scopes):
        plan = Plan(revision=0, settings=self.settings, nodes=list(scopes))
        return planned_frames(plan, self.state, scopes, set())

    def test_single_shot_is_checked_against_whole_film_without_changing_plan(self):
        before = deepcopy(self.state)
        result = self.preview(asset_binding=[2], generate_ref_images=[2])
        self.assertEqual(list(result), [2])
        self.assertEqual(result[2]["continuity_gaps"], ["茶杯", "茶叶"])
        self.assertEqual(result[2]["count"], 1)
        warnings = "".join(coverage_warnings(self.state))
        self.assertIn("设为跨镜基准", warnings)
        self.assertIn("茶人", warnings)
        self.assertNotIn("茶室", warnings)
        self.assertEqual(self.state, before)

    def test_shared_source_frame_covers_only_its_subjects_and_targets(self):
        self.state["assets"] = [card("茶杯", A, [2, 3]), card("茶叶", A, [2]),
                                card("茶人", B, [1, 3], "role")]
        self.state["valid"]["generate_ref_images"] = [1]
        for field in ("first_frame_url", "last_frame_url"):
            self.outputs["generate_ref_images"] = [
                dict(scene_index=1, bindings=[self.state["assets"][2]], **{field: "studio-reference://" + A})]
            warning, = coverage_warnings(self.state)
            self.assertIn("第 3 镜的茶叶", warning)
            self.assertEqual(self.preview(video_generation=[1])[1]["continuity_gaps"], [])
            result = self.preview(asset_binding=[2, 3], generate_ref_images=[2, 3])
            self.assertEqual(result[2]["continuity_gaps"], [])
            self.assertEqual(result[2]["reference_count"], 1)
            self.assertEqual(result[3]["continuity_gaps"], ["茶叶"])

    def test_tail_only_preserves_an_explicitly_reused_source_frame(self):
        self.state["assets"] = [card("茶杯", A, [2, 3])]
        self.outputs["generate_ref_images"] = [dict(scene_index=1, first_frame_url="studio-reference://" + A)]
        self.settings.frame_overrides = {1: "first_last_frame"}
        plan = Plan(revision=0, settings=self.settings, nodes=["generate_ref_images"], reuse_valid=True, tail_only=True)
        decision = planned_frames(plan, self.state, {"generate_ref_images": [1]}, {1})[1]
        self.assertEqual(decision["count"], 1)
        self.assertNotIn("茶杯", decision["continuity_gaps"])

    def test_stale_mock_and_replaced_images_cannot_cover_a_source(self):
        self.state["assets"] = [card("茶杯", A, [2, 3])]
        for valid, prefix, replacing in (([], "studio-reference://", False), ([1], "mock://", False),
                                         ([1], "studio-reference://", True)):
            self.state["valid"]["generate_ref_images"] = valid
            self.outputs["generate_ref_images"] = [dict(scene_index=1, first_frame_url=prefix + A)]
            result = self.preview(generate_ref_images=[1]) if replacing else self.preview(video_generation=[1])
            self.assertIn("茶杯", result[1]["continuity_gaps"])

    def test_video_checks_actual_inputs_even_when_cards_are_available(self):
        self.state["assets"] = [card("茶杯", A, []), card("茶叶", B, [])]
        self.state["valid"]["generate_ref_images"] = [2]
        self.outputs["generate_ref_images"] = [
            dict(scene_index=2, first_frame_url="studio-reference://" + B, bindings=[self.state["assets"][1]])]
        self.assertEqual(self.preview(video_generation=[2])[2]["continuity_gaps"], ["茶杯"])
        self.assertEqual(self.preview(asset_binding=[2], generate_ref_images=[2])[2]["continuity_gaps"], [])
        self.outputs["generate_ref_images"] = [dict(scene_index=2, source="local", first_frame_url="studio-reference://" + B)]
        self.assertEqual(self.preview(video_generation=[2])[2]["continuity_gaps"], ["茶杯"])

    def test_different_keys_unlocked_cards_and_stale_bindings_do_not_hide_gaps(self):
        self.state["assets"] = [card("茶杯", A, [1, 3]), card("茶杯", B, [2]), card("茶叶", A, [], locked=False)]
        self.outputs["asset_binding"] = [dict(scene_index=2, assets=[card("茶杯", A, [])])]
        self.assertEqual(self.preview(generate_ref_images=[2])[2]["continuity_gaps"], ["茶杯", "茶叶"])
        self.state["valid"]["asset_binding"] = [2]
        self.assertEqual(self.preview(generate_ref_images=[2])[2]["continuity_gaps"], [])
        refreshed = self.preview(asset_binding=[2], generate_ref_images=[2])
        self.assertEqual(refreshed[2]["continuity_gaps"], ["茶杯", "茶叶"])

    def test_unrelated_types_and_pending_storyboards_are_excluded(self):
        self.outputs["storyboard"][0]["element_ids"] = ["role_3"]
        self.outputs["key_elements"][2]["name"] = "茶杯"
        self.state["valid"]["storyboard"] = [1, 2]
        self.assertEqual(self.preview(generate_ref_images=[2])[2]["continuity_gaps"], [])
        self.state["valid"]["storyboard"] = [1, 2, 3]
        result = self.preview(storyboard=[3], generate_ref_images=[2, 3])
        self.assertEqual(result[2]["continuity_gaps"], [])
        self.assertEqual(result[3]["binding_state"], "pending")
        self.assertEqual(result[3]["continuity_gaps"], [])
