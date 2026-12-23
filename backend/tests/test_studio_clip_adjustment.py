"""Review individual selections without losing the director's batch or submitting media."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import test_studio_integration as fixtures
from services.project_media import media_path


class ClipAdjustmentTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        for target in ("requests.sessions.Session.request", "agents.director._suggest", "services.project_media.render_local"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("local only")))
            self.addCleanup(guard.assert_not_called)
        self.post("/run", self.plan("禁止生成视频，先人工审片，再自动导出 MP4")["plan"])
        paused = self.wait_for_run("paused")
        state = self.store.get(paused["id"])
        self.files = {}
        cards = [dict(id=uuid4().hex, name=name, version=1) for name in ("车站", "车厢", "海岸")]
        state["outputs"]["asset_binding"] = [dict(scene_index=i, assets=[card]) for i, card in enumerate(cards, 1)]
        state["valid"]["asset_binding"] = [1, 2, 3]
        state["asset_clips"] = []
        for card, length in zip(cards, (6, 7, 8)):
            path = media_path(self.store.path.parent, state["id"], uuid4().hex + ".mp4")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(card["name"].encode())
            self.files[path] = length
            state["asset_clips"].append(dict(clip_id=uuid4().hex, duration=length, ratio="9:16", action=card["name"],
                                             video_url="studio-clip://" + path.name, items=[card]))
        self.clips = [c["clip_id"] for c in state["asset_clips"]]
        self.rev = self.store.save(state, "候选短片")["revision"]
        self.before = self.store.get(paused["id"])
        self.enterContext(patch("services.studio_choices.inspect_clip", side_effect=lambda path:
                                SimpleNamespace(width=720, height=1280, duration=self.files[path], has_audio=True)))

    def chat(self, message, status=200, selected=None):
        return self.post("/chat", dict(revision=self.rev, message=message, selected_shots=selected or []), status)

    def match(self, *overrides, status=200, ids=None, **options):
        return self.post("/asset-clips/match", dict(revision=self.rev, overrides=list(overrides),
                                                   scene_indexes=ids or [], **options), status)

    def test_distinct_offsets_reallocate_scarce_long_candidates_without_widening_scope(self):
        batch = self.chat("自动匹配候选短片，第一镜从第 2.25 秒开始，第二镜入点为 0.5 秒，先看剪辑清单")["matches"]
        self.assertEqual(batch["delivery"]["deliverable"], "manifest")
        self.assertEqual(batch["request"]["scene_indexes"], [1, 2])
        self.assertEqual([(i["source"], i["offset"]) for i in batch["items"]], [("海岸", 2.25), ("车厢", .5)])
        self.assertFalse(batch["skipped"])
        for command in ("给选中的镜头匹配候选短片，第3镜从1秒起", "给第1、2镜匹配候选短片，第3镜从1秒起",
                        "自动匹配候选短片，第2镜从0.5秒起，第2镜从0.5秒起",
                        "给第1、2镜匹配候选短片，第2镜入点为-1秒", "自动匹配候选短片，第1镜从1秒开始到3秒"):
            self.chat(command, 422, [1, 2])
        chosen = self.chat("给选中镜头匹配候选短片，第2镜从1.25秒起", selected=[1, 2])["matches"]
        self.assertEqual([i["offset"] for i in chosen["items"]], [0, 1.25])
        self.assertEqual(self.store.get(self.before["id"]), self.before)

    def test_pin_one_candidate_reassign_other_shots_and_recheck_receipts_before_saving(self):
        first = self.match()
        pin = dict(scene_index=1, clip_id=self.clips[1], offset=1.5)
        adjusted = self.match(pin, dict(scene_index=2, offset=.75))
        self.assertEqual([i["source"] for i in adjusted["items"]], ["车厢", "车站", "海岸"])
        self.assertEqual(adjusted["items"][2]["receipt"], first["items"][2]["receipt"])
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        items = [{k: r[k] for k in ("scene_index", "clip_id", "offset", "receipt")} for r in adjusted["items"]]
        self.post("/asset-clips/adopt-batch", dict(revision=self.rev, items=[items[0], dict(items[1], offset=1)]), 409)
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        saved = self.post("/asset-clips/adopt-batch", dict(revision=self.rev, items=items[:2]))
        self.assertEqual(saved["revision"], self.rev + 1)
        self.assertEqual(saved["director_task"]["id"], self.before["director_task"]["id"])
        self.assertEqual([v["clip_in"] for v in saved["outputs"]["video_generation"]], [1.5, .75])
        self.assertEqual(saved["valid"]["video_generation"], [1, 2])
        self.assertEqual(saved["outputs"]["subtitles"], self.before["outputs"]["subtitles"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.match(pin, status=409)

    def test_invalid_pins_cannot_fall_back_to_unrequested_media_or_expand_the_batch(self):
        pin = dict(scene_index=1, clip_id=self.clips[0], offset=.25)
        self.match(pin, pin, status=422)
        self.match(pin, dict(pin, scene_index=2), status=422)
        self.match(pin, ids=[2, 3], status=422)
        self.match(pin, target="rejected", status=422)
        self.match(dict(pin, offset=2), status=422)
        self.match(dict(pin, clip_id=uuid4().hex), status=422)
        self.match(dict(pin, scene_index=7), ids=[7], status=422)
        self.match(dict(pin, offset=-1), status=422)
        self.match(dict(pin, offset=True), status=422)
        self.match(dict(pin, scene_index=True), status=422)
        skipped = self.match(dict(scene_index=2, offset=10))
        self.assertEqual([i["scene_index"] for i in skipped["skipped"]], [2])
        self.assertIn(2, skipped["adjustable"])
        self.assertEqual(self.store.get(self.before["id"]), self.before)

    def test_checked_sources_only_break_ties_after_coverage_and_material_score(self):
        # With two shots a different choice has more matching cards.
        preferred = [dict(scene_index=i, clip_id=self.clips[2-i]) for i in (1, 2)]
        result = self.match(preferred=preferred, ids=[1, 2])
        self.assertEqual([r["source"] for r in result["items"]], ["车站", "车厢"])
        # Restrict to equal choices and more candidates than shots. The
        # checked candidate must survive the top-N optimization as well.
        state = self.store.get(self.before["id"])
        state["valid"]["asset_binding"] = []
        self.rev = self.store.save(state, "不限定素材卡")["revision"]
        result = self.match(ids=[1], preferred=[dict(scene_index=1, clip_id=self.clips[0])])
        self.assertEqual(result["items"][0]["source"], "车站")
        self.assertNotIn("preferred", result["request"])
        result = self.match(dict(scene_index=2, offset=2.5), ids=[1, 2],
                            preferred=[dict(scene_index=1, clip_id=self.clips[2])])
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["items"][1]["source"], "海岸")
