"""A locked audition can drive the edit without re-synthesizing or generating media."""
from __future__ import annotations

import io
import sys
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import test_studio_integration as fixtures
from services.project_media import SPEECH_RATE, media_path, voice_capacities


class VoiceEditTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.root = studio.studio.store.path.parent
        for target in ("requests.sessions.Session.request", "services.project_media.synthesize_narration",
                       "services.project_media.render_local"):
            call = self.enterContext(patch(target, side_effect=AssertionError("offline edit only")))
            self.addCleanup(call.assert_not_called)

    def prepare(self, *, real_files=False, samples=2 * SPEECH_RATE):
        self.post("/run", self.plan("先做分镜" if real_files else "自动完成整片")["plan"])
        s = self.wait_for_run()
        shots = s["outputs"]["storyboard"]
        for shot in shots:
            shot.update(dialogue_or_voiceover="", caption="早")
        shots[0]["dialogue_or_voiceover"] = "第一班车来了。"
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        if real_files:
            info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
            with patch("services.project_media.inspect_clip", return_value=info):
                for i in (1, 2):
                    response = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}",
                                                files={"file": ("original.mp4", f"clip-{i}".encode())})
                    self.assertEqual(response.status_code, 200, response.text)
                    s = response.json()
        data = io.BytesIO()
        with wave.open(data, "wb") as track:
            track.setparams((1, 2, SPEECH_RATE, 0, "NONE", "not compressed"))
            track.writeframes(b"\x02\0" * samples + b"\0\0" * 500)
        response = self.client.post(f"{self.path}/recordings/1?revision={s['revision']}",
                                    files={"file": ("line.wav", data.getvalue())})
        self.assertEqual(response.status_code, 200, response.text)
        s = self.post("/review", dict(revision=response.json()["revision"], target="voiceover",
                                     scene_index=1, verdict="approved"))
        s = self.post("/lock", dict(revision=s["revision"], node="voiceover", scene_index=1, locked=True))
        videos = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=videos[i - 1]["version_id"], clip_in=start, duration=length,
                     muted=n == 1, transition="cut" if n else "fade")
                for n, (i, start, length) in enumerate(((1, .5, 1), (2, 0, 4), (1, 2.5, 2.5), (1, 0, 1.5)))]
        return self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts,
                                               mix=dict(source=15, narration=90, music=0, duck=True)))

    def save(self, draft, status=200):
        response = self.client.post(self.path + "/edit-decision",
                                    json={k: draft[k] for k in ("revision", "cuts", "mix", "instruction")},
                                    headers={"X-Studio-Confirm": draft["voice_fit"]["receipt"]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_director_fits_each_short_occurrence_and_preserves_voice_and_mix(self):
        s = self.prepare()
        rev = s["revision"]
        self.assertEqual(s["review"]["voice_overruns"], [1])
        command = "按定版旁白调整剪辑，先看剪辑清单"
        draft = self.post("/chat", dict(revision=rev, message=command))["edit_proposal"]
        self.assertEqual(draft["delivery"]["deliverable"], "manifest")
        self.assertTrue(draft["simulated"])
        fit = draft["voice_fit"]
        self.assertEqual((fit["original"], fit["target"]), (9, 10.5))
        self.assertEqual([row["position"] for row in fit["changes"]], [1, 4])
        self.assertEqual([row["duration"] for row in draft["cuts"]], [2, 4, 2.5, 2])
        for old, new in zip(s["edit_decision"]["cuts"], draft["cuts"]):
            self.assertEqual(old, dict(new, duration=old["duration"]))
        self.assertEqual(draft["mix"], s["edit_decision"]["mix"])
        self.assertEqual(self.client.get(self.path).json()["revision"], rev)
        modified = dict(draft, cuts=[dict(c, muted=True) for c in draft["cuts"]])
        self.save(modified, 409)
        saved = self.save(draft)
        self.assertFalse(saved["review"]["voice_overruns"])
        self.assertEqual(saved["voice_approvals"], s["voice_approvals"])
        self.assertEqual(saved["locks"], s["locks"])
        for key in ("voiceover", "video_generation", "storyboard"):
            self.assertEqual(saved["outputs"][key], s["outputs"][key])
        preview = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertNotIn(1, preview["scopes"].get("voiceover", []))
        self.post("/run", preview["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["outputs"]["video_integration"]["duration"], 10.5)
        self.assertEqual(done["outputs"]["timeline"][3]["voice_approval"], s["voice_approvals"]["1"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.post("/edit-decision/fit-voice", dict(revision=done["revision"]), status=422)

    def test_fixed_total_reallocates_only_spare_time_and_respects_sample_boundaries(self):
        samples = SPEECH_RATE * 2 + 1
        s = self.prepare(samples=samples)
        payload = dict(revision=s["revision"], keep_duration=True)
        draft = self.post("/edit-decision/fit-voice", payload)
        via_chat = self.post("/chat", dict(revision=s["revision"], message="按定版旁白调整剪辑，保持总时长"))["edit_proposal"]
        self.assertEqual(via_chat["cuts"], draft["cuts"])
        self.assertEqual(draft["voice_fit"]["target"], 9)
        self.assertEqual([r["position"] for r in draft["voice_fit"]["changes"]], [1, 2, 4])
        self.assertGreaterEqual(voice_capacities(draft["cuts"])[1], samples)
        self.assertEqual(draft["cuts"][2]["duration"], 2.5)
        self.assertAlmostEqual(sum(c["duration"] for c in draft["cuts"]), 9)
        cuts = s["edit_decision"]["cuts"]
        cuts[1]["duration"] = .2
        smaller = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts))
        payload["revision"] = smaller["revision"]
        self.assertIn("总时长", self.post("/edit-decision/fit-voice", payload, 422)["detail"])
        cuts[0]["clip_in"] = 4
        limited = self.post("/edit-decision", dict(revision=smaller["revision"], cuts=cuts))
        self.assertIn("第 1 段", self.post("/edit-decision/fit-voice", dict(revision=limited["revision"]), 422)["detail"])
        self.assertEqual(self.client.get(self.path).json()["revision"], limited["revision"])

    def test_delivery_rechecks_ranges_and_media_changes_invalidate_the_draft(self):
        s = self.prepare(real_files=True)
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.studio_review.inspect_clip", return_value=info):
            for index in (1, 2):
                s = self.post("/review", dict(revision=s["revision"], target="video_generation",
                                             scene_index=index, verdict="approved"))
        rev = s["revision"]
        draft = self.post("/chat", dict(revision=rev, message="按定版旁白调整剪辑，先人工审片，再导出720p MP4"))["edit_proposal"]
        self.assertFalse(draft["simulated"])
        self.assertEqual(draft["voice_fit"]["review_again"], [1])
        row = s["outputs"]["video_generation"][0]
        for uri in (s["voice_approvals"]["1"]["audio"], row["video_url"]):
            path = media_path(self.root, s["id"], uri.split("//")[1])
            contents = path.read_bytes()
            path.write_bytes(contents[:-2] + b"xx")
            self.save(draft, 409)
            path.write_bytes(contents)
        saved = self.save(draft)
        preview = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertFalse(preview["real_media"])
        self.assertEqual(preview["plan"]["export_resolution"], "720p")
        self.assertIn("人工审片通过第 1 镜", str(preview["goal"]["blockers"]))
        self.assertNotIn("video_integration", preview["scopes"])
        self.assertNotIn(1, preview["scopes"].get("voiceover", []))

    def test_overrun_holds_only_delivery_then_resumes_original_goal_after_fitting(self):
        s = self.prepare(real_files=True)
        preview = self.plan("禁止生成图片和视频，使用定版旁白，自动导出720p MP4", s["revision"])
        self.assertIn("第 1 镜定版旁白超出", str(preview["goal"]["blockers"]))
        self.assertEqual(preview["scopes"]["quality_check"], [1, 2])
        self.assertNotIn("video_integration", preview["scopes"])
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", preview["plan"])
            waiting = self.wait_for_run("paused")
        self.assertEqual(waiting["director_task"]["status"], "waiting_input")
        self.assertEqual(waiting["valid"]["subtitles"], [1, 2])
        draft = self.post("/chat", dict(revision=waiting["revision"], message="按定版旁白调整剪辑"))["edit_proposal"]
        saved = self.save(draft)
        self.assertEqual(saved["director_task"]["id"], waiting["director_task"]["id"])
        preview = self.plan("继续", saved["revision"])
        self.assertFalse(preview["goal"]["blockers"])
        self.assertEqual(preview["scopes"], dict(quality_check=[1], timeline=[0], video_integration=[0], asset_management=[0]))
        self.assertEqual(preview["plan"]["export_resolution"], "720p")
        self.assertEqual(saved["voice_approvals"], s["voice_approvals"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
