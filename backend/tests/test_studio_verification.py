"""Director checks at tool boundaries, without model requests or rendering."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import test_studio_integration as fixtures
from tools import production


class VerificationTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run
    plan = fixtures.StudioIntegrationTests.plan

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        for target in ("requests.sessions.Session.request", "services.project_media.render_local"):
            tool = self.enterContext(patch(target, side_effect=AssertionError("offline only")))
            self.addCleanup(tool.assert_not_called)
        self.post("/run", self.plan("先做分镜")["plan"])
        self.state = self.wait_for_run()

    def request(self, *nodes, ids=()):
        return dict(revision=self.state["revision"], settings=self.state["settings"], nodes=nodes,
                    scene_indexes=list(ids), goal={})

    def test_dropped_card_and_unexpected_reference_are_rebound_only_for_the_affected_shots(self):
        card = dict(name="茶具", kind="object", locked=True, scene_indexes=[2, 3])
        self.state = self.post("/assets", dict(revision=self.state["revision"], card=card))
        calls = []

        def drift(task):
            rows = production.bind_assets(task)
            if not calls:
                rows[1]["assets"] = []
                rows[2]["assets"][0]["references"] = [{"key": "wrong", "view": "过期视角"}]
            calls.append(task.indexes)
            return rows

        with patch.dict(production.TOOLS, asset_binding=drift):
            self.post("/run", self.request("asset_binding"))
            result = self.wait_for_run()
        self.assertEqual(calls, [[1, 2, 3], [2, 3]])
        finding, = result["director_task"]["findings"]
        self.assertEqual(finding["scope"], [2, 3])
        self.assertIn("resolved", finding)
        self.assertEqual(result["valid"]["asset_binding"], [1, 2, 3])
        for row in result["outputs"]["asset_binding"][1:]:
            self.assertEqual(row["assets"][0]["id"], result["assets"][0]["id"])
            self.assertFalse(row["assets"][0]["references"])
        self.assertNotIn("generate_ref_images", result["outputs"])

    def test_outdated_voice_only_rebuilds_that_shot_before_subtitles(self):
        calls = []

        def drift(task):
            rows = production.voiceover(task)
            if not calls:
                rows[1].update(text="过期旁白", duration=99)
            calls.append(task.indexes)
            return rows

        request = self.request("voiceover", "subtitles")
        with patch.dict(production.TOOLS, voiceover=drift):
            trial = self.post("/trial-plan", request)
            self.assertEqual([r["status"] for r in trial["steps"]], ["failed", "blocked"])
            self.assertIn("第 2 镜", trial["steps"][0]["detail"])
            self.assertEqual(self.client.get(self.path).json()["revision"], self.state["revision"])
            calls.clear()
            self.post("/run", request)
            result = self.wait_for_run()
        self.assertEqual(calls, [[1, 2, 3], [2]])
        self.assertIn("resolved", result["director_task"]["findings"][0])
        self.assertEqual(result["outputs"]["voiceover"][1]["duration"], 5)
        self.assertNotIn("过期旁白", str(result["outputs"]))
        self.assertEqual(result["valid"]["subtitles"], [1, 2, 3])

    def test_invalid_audition_pauses_without_calling_speech_twice(self):
        def drift(task):
            rows = production.voiceover(task)
            rows[0]["text"] = "其他镜头的台词"
            return rows

        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture) as speech, \
                patch.dict(production.TOOLS, voiceover=drift):
            self.post("/run", self.plan("试听第 2 镜的旁白", self.state["revision"])["plan"])
            result = self.wait_for_run("paused")
        self.assertEqual(speech.call_count, 1)
        self.assertEqual(result["director_task"]["replans"], 0)
        self.assertEqual(result["run"]["remaining"]["voiceover"], [2])
        self.assertNotIn(2, result["valid"]["voiceover"])

    def test_restored_project_can_adopt_a_valid_historical_timeline_without_an_active_run(self):
        self.post("/run", self.plan("先看剪辑清单", self.state["revision"])["plan"])
        completed = self.wait_for_run()
        timeline = next(row for row in completed["logs"] if row["node"] == "timeline")
        restored = self.post(f"/restore/{completed['revision']}", dict(revision=completed["revision"]))
        self.assertIsNone(restored["run"])
        request = dict(revision=restored["revision"])
        trial = self.post(f"/trace/{timeline['revision']}/trial", request)
        self.assertFalse(trial["blockers"])
        adopted = self.post(f"/trials/{trial['id']}/adopt", request)
        self.assertEqual(adopted["outputs"]["timeline"], completed["outputs"]["timeline"])
        self.assertFalse(adopted["valid"]["video_integration"])
        self.assertIsNone(adopted["run"])

    def test_failed_and_simulated_checks_cannot_claim_approval_or_successful_file_inspection(self):
        from services.studio_edit import inspection_issue

        clip = dict(scene_index=2, version_id="v", video_url="studio-clip://fixture", duration=5)
        report = dict(version_id="v", ranges=[[0, 5]], file_status="failed", visual_check="人工通过")
        self.assertIn("人工", inspection_issue(clip, report, []))
        self.assertFalse(inspection_issue(clip, dict(report, visual_check="文件变化，需重新审片"), []))
        mock = dict(clip, video_url="mock://video/fixture")
        invalid = dict(report, file_status="passed", visual_check="未检查画面")
        self.assertIn("模拟", inspection_issue(mock, invalid, []))
        self.assertFalse(inspection_issue(mock, dict(invalid, file_status="simulated"), []))

    def test_quality_evidence_must_belong_to_the_version_range_and_human_decision(self):
        info = SimpleNamespace(width=720, height=1280, duration=8, has_audio=True, video_index=0)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in range(1, 4):
                response = self.client.post(f"{self.path}/footage/{i}?revision={self.state['revision']}",
                                            files={"file": ("original.mp4", f"LOCAL{i}".encode())})
                self.assertEqual(response.status_code, 200, response.text)
                self.state = response.json()
        calls = []

        def drift(task):
            rows = production.quality(task)
            if not calls:
                rows[0].pop("version_id")
                rows[1].update(ranges=[[1, 6]])
                rows[2].update(visual_check="人工通过")
            calls.append(task.indexes)
            return rows

        with patch("services.studio_review.inspect_clip", return_value=info), \
                patch("services.studio_review._inspect_range"), patch.dict(production.TOOLS, quality_check=drift):
            self.post("/run", self.request("quality_check"))
            result = self.wait_for_run()
            self.assertEqual(calls, [[1, 2, 3], [1, 2, 3]])
            self.assertIn("resolved", result["director_task"]["findings"][0])
            self.assertTrue(all(r["visual_check"] == "未检查画面" for r in result["outputs"]["quality_check"]))
            calls.clear()
            revision = result["logs"][-1]["revision"]
            trial = self.post(f"/trace/{revision}/trial", dict(revision=result["revision"]))
            self.assertTrue(trial["blockers"])
            self.post(f"/trials/{trial['id']}/adopt", dict(revision=result["revision"]), status=409)
            self.assertEqual(self.client.get(self.path).json()["revision"], result["revision"])
