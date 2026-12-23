"""Exact source timecode reuse, including aliases imported through different entry points."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import test_studio_integration as fixtures
from services.project_media import media_path


class RepeatedFootageTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def plan(self, message, revision):
        return self.post("/chat", dict(message=message, revision=revision))

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.root = studio.studio.store.path.parent
        for target in ("requests.sessions.Session.request", "services.project_media.synthesize_narration",
                       "services.project_media.render_local"):
            tool = self.enterContext(patch(target, side_effect=AssertionError("offline only")))
            self.addCleanup(tool.assert_not_called)
        info = SimpleNamespace(width=720, height=1280, duration=9, has_audio=True)
        self.enterContext(patch("services.project_media.inspect_clip", return_value=info))
        self.enterContext(patch("services.studio_choices.inspect_clip", return_value=info))
        self.enterContext(patch("services.studio_review.inspect_clip", return_value=info))
        self.enterContext(patch("tools.production.check_clip", side_effect=fixtures.checked_fixture))
        self.post("/run", self.plan("先做分镜", 0)["plan"])
        self.state = self.wait_for_run()
        self.upload(1)

    def upload(self, index, body=b"original"):
        result = self.client.post(f"{self.path}/footage/{index}?revision={self.state['revision']}",
                                  files={"file": (f"{index}.mp4", body)})
        self.assertEqual(result.status_code, 200, result.text)
        self.state = result.json()

    def cut(self, *items):
        versions = {r["scene_index"]: r["version_id"] for r in self.state["outputs"]["video_generation"]}
        cuts = [dict(scene_index=i, version_id=versions[i], clip_in=start, duration=duration,
                     transition="fade" if n % 2 else "cut", muted=n == 2)
                for n, (i, start, duration) in enumerate(items)]
        self.state = self.post("/edit-decision", dict(revision=self.state["revision"], cuts=cuts,
                               mix=dict(source=30, narration=99, music=0, duck=True)))

    def save(self, proposal, status=200):
        result = self.client.post(self.path + "/edit-decision",
                                  json={k: proposal[k] for k in ("revision", "cuts", "mix", "instruction")},
                                  headers={"x-studio-confirm": proposal["separation"]["receipt"]})
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def test_auto_match_skips_same_bytes_at_another_path_but_allows_deliberate_single_adoption(self):
        path = f"{self.path}/asset-clips/import?revision={self.state['revision']}"
        added = self.client.post(path, files=[("files", ("other.mp4", b"new")),
                                              ("files", ("renamed.mp4", b"original"))]).json()
        revision = added["revision"]
        new, duplicate = added["asset_clips"]
        batch = self.post("/asset-clips/match", dict(revision=revision))
        self.assertEqual([r["clip_id"] for r in batch["items"]], [new["clip_id"]])
        self.assertEqual(len(batch["skipped"]), 2)
        self.assertIn("已用于", self.post("/asset-clips/match", dict(revision=revision, overrides=[
            dict(scene_index=2, clip_id=duplicate["clip_id"], offset=0)]), status=422)["detail"])
        self.assertEqual(self.plan("给第 2 镜推荐候选短片", revision)["adoption"]["clip_id"], new["clip_id"])
        single = self.plan("把最新候选短片放到第 2 镜", revision)["adoption"]
        self.assertEqual(single["clip_id"], duplicate["clip_id"])
        self.assertEqual(self.client.get(self.path).json()["revision"], revision)

    def test_source_timecodes_are_compared_by_content_without_double_counting_or_using_the_cut_order_as_ids(self):
        self.upload(2)
        self.upload(3, b"different")
        self.cut((2, .25, 2), (1, 2.25, 1), (3, 1, 2), (1, 1.25, 2.5), (2, 1.5, 1))
        report = self.state["review"]["repetition"]
        self.assertEqual((report["checked"], report["total"], report["seconds"]), (5, 5, 3))
        first, last = report["items"]
        self.assertEqual((first["position"], first["scene_index"], first["earlier"], first["seconds"]),
                         (4, 1, [1, 2], 2))
        self.assertEqual((last["position"], last["earlier"], last["seconds"]), (5, [1, 2, 4], 1))
        observed = self.plan("检查重复用片", self.state["revision"])["project"]
        answer = observed["history"][-1]["content"]
        self.assertIn("第 4 段", answer)
        self.assertIn("第 5 段", answer)
        self.assertIn("3 秒", answer)
        self.assertEqual(observed["outputs"], self.state["outputs"])
        self.assertEqual(observed["edit_decision"], self.state["edit_decision"])
        self.assertNotIn("studio-clip", answer)

    def test_draft_preserves_clean_intervals_and_parent_and_reopens_only_changed_review(self):
        self.upload(2)
        self.cut((2, 0, 2), (1, .5, 1.25), (2, 2.5, 1.5), (1, 6, 2))
        for i in (1, 2):
            self.state = self.post("/review", dict(revision=self.state["revision"], target="video_generation",
                                                    scene_index=i, verdict="approved"))
        plan = self.plan("禁止生成视频，自动导出 MP4，先人工审片", self.state["revision"])["plan"]
        self.post("/run", dict(plan, pause_after="timeline"))
        done = self.wait_for_run("paused")
        before = done["edit_decision"]
        draft = self.plan("自动避开重复用片，先看剪辑清单", done["revision"])["edit_proposal"]
        self.assertEqual(draft["delivery"]["deliverable"], "manifest")
        self.assertEqual(self.client.get(self.path).json()["revision"], done["revision"])
        self.assertEqual(draft["mix"], before["mix"])
        self.assertEqual(draft["cuts"], [dict(row, clip_in=4) if n == 2 else row
                                         for n, row in enumerate(before["cuts"], 1)])
        self.assertEqual(draft["separation"]["review_again"], [1])
        self.assertEqual(draft["separation"]["changes"][0]["position"], 2)
        self.save({**draft, "cuts": before["cuts"]}, 409)
        saved = self.save(draft)
        self.assertFalse(saved["review"]["repetition"]["items"])
        self.assertEqual(saved["valid"]["quality_check"], [2])
        self.assertEqual(saved["review"]["outdated_reviews"], [1])
        for key in ("voiceover", "subtitles", "video_generation", "storyboard"):
            self.assertEqual(saved["outputs"][key], done["outputs"][key])
        self.assertEqual(saved["valid"]["timeline"], [])
        self.assertEqual(saved["director_task"]["id"], done["director_task"]["id"])
        remaining = self.post("/resume-preview", dict(revision=saved["revision"]))
        self.assertIn("人工审片通过第 1 镜", str(remaining["goal"]["blockers"]))
        self.assertNotIn("video_integration", remaining["scopes"])
        self.save(draft, 409)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_no_feasible_gap_and_changed_or_missing_file_never_mutate_the_cut(self):
        self.cut((1, 1, 5), (1, 1, 5))
        response = self.post("/edit-decision/separate", dict(revision=self.state["revision"]), 422)
        self.assertIn("第 2 段", response["detail"])
        self.cut((1, 1, 1.5), (1, 1, 1.5))
        rev = self.state["revision"]
        draft = self.post("/edit-decision/separate", dict(revision=rev))
        self.assertEqual(draft["cuts"][1]["clip_in"], 2.5)
        row = self.state["outputs"]["video_generation"][0]
        path = media_path(self.root, self.state["id"], row["video_url"].removeprefix("studio-clip://"))
        path.write_bytes(b"modified")
        self.save(draft, 409)
        after = self.client.get(self.path).json()
        self.assertEqual(after["revision"], rev)
        self.assertEqual(after["review"]["repetition"]["checked"], 0)
        self.assertFalse(after["review"]["repetition"]["items"])
        self.assertEqual(after["edit_decision"], self.state["edit_decision"])

    def test_separation_can_reconsider_a_nearby_gap_without_moving_clean_cuts(self):
        # Keep [3, 4). Greedily moving the 3 s repeat to [4, 7) would
        # strand the last 2.5 s repeat. The only solution fills [0, 3) first.
        self.cut((1, 3, 1), (1, 3, 3), (1, 3, 2.5), (1, 3, 2.5))
        before = self.state["edit_decision"]["cuts"]
        draft = self.post("/edit-decision/separate", dict(revision=self.state["revision"]))
        self.assertEqual(draft["cuts"], [dict(cut, clip_in=start)
                                        for cut, start in zip(before, (3, 0, 4, 6.5))])
        self.assertEqual([change["position"] for change in draft["separation"]["changes"]], [2, 3, 4])
        self.assertEqual(self.client.get(self.path).json()["edit_decision"]["cuts"], before)
        self.assertEqual(self.save(draft)["review"]["repetition"]["seconds"], 0)
