"""Verify the director's export and archive against the adopted versions."""
from __future__ import annotations

import hashlib
import io
import json
import unittest
import wave
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import test_studio_integration as fixtures
from services.local_edit import subtitle_file
from services.project_media import SPEECH_RATE, media_path, voice_capacities
from tools.production import TOOLS, archive, integrate


class DeliveryTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        self.project = self.initial["id"]
        self.root = self.store.path.parent
        for target in ("requests.sessions.Session.request", "agents.director._suggest"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("offline")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(patch("tools.production.check_clip", side_effect=fixtures.checked_fixture))
        self.export = self.enterContext(patch("services.project_media.render_local", side_effect=self.render))

    def render(self, files, target, **kwargs):
        target.write_bytes(b"local movie")
        duration = sum(n for _, n in kwargs["cuts"])
        if kwargs["subtitles"]:
            target.with_suffix(".srt").write_bytes(subtitle_file(kwargs["subtitles"], duration).encode())
        return dict(duration_seconds=duration)

    def preview(self, caption="地铁到站", narration=""):
        info = SimpleNamespace(width=720, height=1280, duration=4.25, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(self.path + "/asset-clips/import?revision=0",
                                        files={"files": ("private-name.mp4", b"original clip")})
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        item = dict(clip_id=state["asset_clips"][0]["clip_id"], offset=.25, duration=2.75, caption=caption,
                    narration=narration)
        with patch("services.studio_choices.inspect_clip", return_value=info):
            draft = self.post("/asset-clips/assemble/preview", dict(
                revision=1, items=[item, dict(item, offset=1, narration="")]))
            saved = self.client.post(self.path + "/asset-clips/assemble", json=draft["request"],
                                     headers={"X-Studio-Confirm": draft["receipt"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        return self.plan("不补拍，旁白先试听定版，再导出 720p MP4" if narration else
                         "不补拍，用已有片段导出 720p MP4", saved.json()["revision"])

    @staticmethod
    def wav(frames):
        data = io.BytesIO()
        with wave.open(data, "wb") as f:
            f.setparams((1, 2, SPEECH_RATE, 0, "NONE", "not compressed"))
            f.writeframes(b"\x82\x02" * frames)
        return data.getvalue()

    def test_fractional_edit_accepts_exact_samples_and_reuses_the_approved_wav(self):
        self.preview(narration="下一站海边")
        state = self.store.get(self.project)
        self.assertEqual(state["outputs"]["storyboard"][0]["duration"], 2)
        capacity = voice_capacities(state["edit_decision"]["cuts"])[1]
        path = self.path + "/recordings/1?revision=" + str(state["revision"])
        invalid = self.client.post(path, files={"file": ("line.wav", self.wav(capacity + 1))})
        self.assertEqual(invalid.status_code, 422)
        self.assertIn("2.75", invalid.json()["detail"])
        self.assertEqual(self.store.get(self.project), state)
        upload = self.client.post(path, files={"file": ("line.wav", self.wav(capacity))})
        self.assertEqual(upload.status_code, 200, upload.text)
        approved = self.post("/review", dict(revision=upload.json()["revision"], target="voiceover", scene_index=1,
                                             verdict="approved"))
        self.assertFalse(approved["review"]["narration_pending"])
        self.assertFalse(approved["review"]["voice_overruns"])
        self.assertEqual(approved["review"]["recording_limits"]["1"], 2.75)
        self.assertEqual(approved["voice_approvals"]["1"]["wav_frames"], capacity)
        self.assertIn("已能容纳", self.post("/edit-decision/fit-voice", dict(revision=approved["revision"]), 422)["detail"])
        trim = self.post("/rough-cut", dict(revision=approved["revision"], seconds=4))
        self.assertEqual(trim["cuts"][0]["duration"], 2.75)
        replaced = self.client.post(self.path + f"/recordings/1?revision={approved['revision']}",
                                    files={"file": ("other.wav", self.wav(1000))})
        self.assertEqual(replaced.status_code, 200, replaced.text)
        switched = self.post("/voice-version", dict(revision=replaced.json()["revision"], scene_index=1,
                                                     version_id=approved["voice_approvals"]["1"]["version_id"]))
        self.assertEqual(switched["voice_approvals"], approved["voice_approvals"])
        # A shorter edit or resetting to whole-second shots must not truncate an approved recording.
        shorter = self.post("/edit-decision", dict(revision=switched["revision"], cuts=[]))
        self.assertEqual(shorter["review"]["voice_overruns"], [1])
        proposal = self.post("/edit-decision/fit-voice", dict(revision=shorter["revision"]))
        self.assertGreaterEqual(voice_capacities(proposal["cuts"])[1], capacity)
        fixed = self.post("/edit-decision", dict(revision=shorter["revision"], cuts=state["edit_decision"]["cuts"]))
        self.assertFalse(fixed["review"]["voice_overruns"])
        plan = self.plan("不补拍，旁白先试听定版，再导出 720p MP4", fixed["revision"])
        self.assertNotIn(1, plan["scopes"].get("voiceover", []))
        def verify_audio(files, target, **options):
            with wave.open(str(options["audio"]), "rb") as bed:
                self.assertEqual(bed.readframes(capacity), b"\x82\x02" * capacity)
            return self.render(files, target, **options)
        self.export.side_effect = verify_audio
        with patch("services.project_media.synthesize_narration", side_effect=AssertionError("no new speech")):
            self.post("/run", plan["plan"])
            done = self.wait_for_run()
        self.assertEqual(done["voice_approvals"], approved["voice_approvals"])
        self.assertEqual(done["outputs"]["video_integration"]["export_mode"], "narration")
        self.assertTrue(self.package(done)[0]["ready"])
        bundle = self.client.get(self.path + "/bundle", params=dict(revision=done["revision"]))
        restored = self.client.post("/studio/projects/import", files={"file": ("snapshot.zip", bundle.content)})
        self.assertEqual(restored.status_code, 200, restored.text)
        copy = restored.json()
        self.assertFalse(copy["review"]["voice_overruns"])
        self.assertEqual(copy["voice_approvals"], approved["voice_approvals"])
        result = self.client.post(f"/studio/projects/{copy['id']}/delivery-check", json=dict(revision=copy["revision"]))
        self.assertTrue(result.json()["ready"], result.text)

    def test_local_audition_uses_fractional_cut_even_when_started_as_a_single_step(self):
        self.preview(narration="下一站海边")
        state = self.store.get(self.project)
        capacity = voice_capacities(state["edit_decision"]["cuts"])[1]
        def speak(items):
            from pathlib import Path
            Path(items[0]["path"]).write_bytes(self.wav(capacity))
        with patch("services.offline_speech._speak", side_effect=speak) as speech:
            self.post("/run", self.plan("试听第1镜旁白", state["revision"])["plan"])
            ready = self.wait_for_run()
        speech.assert_called_once()
        take, = ready["outputs"]["voiceover"]
        self.assertEqual(take["wav_frames"], capacity)
        self.assertEqual(take["duration"], 2)
        self.assertEqual(ready["director_task"]["status"], "completed")
        self.export.assert_not_called()

    def test_manifest_and_archive_are_checked_independently_and_repaired_once_each(self):
        calls = []
        def wrong_manifest(task):
            result = integrate(task)
            if "manifest" not in calls:
                # Keep the original timeline hash to exercise the actual references.
                result["tracks"][1]["clip_in"] = 10
            calls.append("manifest")
            return result

        def wrong_archive(task):
            result = archive(task)
            if "archive" not in calls:
                result["acceptance"]["shots"][0]["voice_version"] = "other"
            calls.append("archive")
            return result

        with patch.dict(TOOLS, video_integration=wrong_manifest, asset_management=wrong_archive):
            self.post("/run", self.plan("自动完成整片")["plan"])
            state = self.wait_for_run()
        self.assertEqual(calls, ["manifest", "manifest", "archive", "archive"])
        task, out = state["director_task"], state["outputs"]
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["replans"], 2)
        self.assertEqual([r["node"] for r in task["findings"]], self.nodes[12:])
        self.assertTrue(all(row["resolved"] for row in task["findings"]))
        self.assertEqual(out["timeline"], out["video_integration"]["tracks"])
        self.assertEqual(out["asset_management"]["delivery"], out["video_integration"])
        self.assertEqual(out["asset_management"]["acceptance"]["shots"][0]["voice_version"],
                         out["timeline"][0]["voice_version"])
        self.export.assert_not_called()

    def test_repeated_manifest_defect_does_not_loop_and_is_visible_in_dry_run(self):
        def drift(task):
            return dict(integrate(task), duration=999)
        plan = self.plan("自动完成整片")["plan"]
        with patch.dict(TOOLS, video_integration=drift):
            trial = self.post("/trial-plan", plan)
            self.assertFalse(trial["passed"])
            self.assertEqual([row["status"] for row in trial["steps"][-2:]], ["failed", "blocked"])
            self.post("/run", plan)
            state = self.wait_for_run("paused")
        self.assertEqual(state["run"]["pending"], self.nodes[12:])
        self.assertEqual(state["director_task"]["replans"], 1)
        self.assertEqual([r["action"] for r in state["director_task"]["findings"]], ["repair", "pause"])
        self.assertFalse(state["valid"]["video_integration"])
        self.assertNotIn("asset_management", state["outputs"])
        self.post("/run", self.plan("继续", state["revision"])["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual([r["node"] for r in done["logs"][len(state["logs"]):]], self.nodes[12:])

    def test_actual_export_with_mismatched_edit_is_held_for_new_preview_not_auto_repeated(self):
        preview = self.preview()
        with patch.dict(TOOLS, video_integration=lambda t: dict(integrate(t), edit_id="wrong")):
            self.post("/run", preview["plan"])
            state = self.wait_for_run("paused")
        self.assertEqual(state["director_task"]["replans"], 0)
        self.assertEqual(state["run"]["pending"], self.nodes[12:])
        self.assertFalse(state["valid"]["video_integration"])
        self.assertEqual(self.export.call_count, 1)
        next_plan = self.plan("继续", state["revision"])
        self.assertEqual(next_plan["scopes"], {"video_integration": [0], "asset_management": [0]})
        self.post("/run", next_plan["plan"])
        done = self.wait_for_run()
        self.assertEqual(self.export.call_count, 2)
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["timeline"], state["outputs"]["timeline"])
        self.assertTrue(done["director_task"]["findings"][-1]["resolved"])

    def test_wrong_resolution_even_with_consistent_dimensions_is_not_the_confirmed_plan(self):
        plan = self.preview()["plan"]
        self.assertEqual(plan["export_resolution"], "720p")
        with patch.dict(TOOLS, video_integration=lambda t: dict(integrate(t), resolution="480p", size="480×854")):
            self.post("/run", plan)
            held = self.wait_for_run("paused")
        self.assertFalse(held["valid"]["video_integration"])
        self.assertEqual(held["run"]["pending"], self.nodes[12:])
        self.assertEqual(self.export.call_count, 1)
        self.assertIn("规格", held["director_task"]["findings"][-1]["detail"])
        retry = self.plan("继续", held["revision"])["plan"]
        self.assertEqual(retry["export_resolution"], "720p")
        self.post("/run", retry)
        saved = self.wait_for_run()
        self.assertEqual(saved["outputs"]["video_integration"]["size"], "720×1280")
        self.assertTrue(self.package(saved)[0]["ready"])

    def test_packaging_refuses_inconsistent_export_details_and_extra_private_metadata(self):
        from services.studio_delivery import check, delivery_issue
        plan = self.preview()["plan"]
        self.post("/run", plan)
        state = self.wait_for_run()
        original = state["outputs"]["video_integration"]
        self.assertFalse(delivery_issue(state, manifest=False, plan=plan))
        for changes in (dict(size="source/project/private-name.mp4"), dict(format="清单"),
                        dict(enhanced=1), dict(resolution="1080p"), dict(audio_mode="仅背景音乐"),
                        dict(music_key="other"), dict(export_mode="narration"),
                        dict(subtitle_sha256="a"*64)):
            with self.subTest(changes=changes):
                other = deepcopy(state)
                other["valid"]["asset_management"] = []
                other["outputs"]["video_integration"].update(changes)
                result = check(self.root, other)
                self.assertFalse(result["ready"])
                self.assertNotIn("receipt", result)
                self.assertNotIn("private-name", json.dumps(result))
        original["enhanced"] = not plan["export_enhance"]
        self.assertTrue(delivery_issue(state, manifest=False, plan=plan))
        self.assertEqual(self.export.call_count, 1)

    def package(self, state, status=200):
        report = self.post("/delivery-check", {"revision": state["revision"]})
        self.assertEqual(report["revision"], state["revision"])
        response = self.client.get(self.path + "/delivery-package",
                                   params={"revision": state["revision"], "receipt": report.get("receipt") or "0"*64})
        self.assertEqual(response.status_code, status, response.text[:200] if status != 200 else "")
        return report, response

    def test_only_the_movie_srt_and_public_metadata_leave_the_project(self):
        self.post("/run", self.preview()["plan"])
        state = self.wait_for_run()
        report, review_copy = self.package(state)
        self.assertTrue(report["ready"])
        self.assertEqual(report["verdict"], "unchecked")
        self.assertIn("preview", review_copy.headers["content-disposition"])
        self.assertNotIn("approved", review_copy.headers["content-disposition"])
        approved = self.post("/review", dict(revision=state["revision"], target="video_integration", scene_index=0,
                                             verdict="approved", note="private notes"))
        self.assertEqual(self.client.get(self.path + "/delivery-package", params={
            "revision": state["revision"], "receipt": report["receipt"]}).status_code, 409)
        report, result = self.package(approved)
        self.assertEqual(report, self.post("/chat", dict(revision=approved["revision"], message="帮我检查成片交付包",
                                                        use_llm=True))["delivery_check"])
        self.assertEqual(report["verdict"], "approved")
        self.assertIn("approved", result.headers["content-disposition"])
        with ZipFile(io.BytesIO(result.content)) as package:
            self.assertEqual(set(package.namelist()), {"movie.mp4", "subtitles.srt", "delivery.json"})
            data = json.loads(package.read("delivery.json"))
            self.assertEqual(data["review"], "approved")
            self.assertEqual(data["segments"], 2)
            self.assertEqual(data["duration_seconds"], 5.5)
            self.assertEqual(package.read("movie.mp4"), b"local movie")
            self.assertEqual(package.read("subtitles.srt"), self.client.get(self.path + "/subtitles.srt").content)
            self.assertIn("00:00:02,750 --> 00:00:05,500", package.read("subtitles.srt").decode())
            public = package.read("delivery.json").decode()
            for private in ("private-name", "private notes", "地铁到站", self.project, "studio-clip",
                            "history", "memory", "prompt", "assets", "user_request", "version_id"):
                self.assertNotIn(private, public)
            for entry in data["files"]:
                body = package.read(entry["name"])
                self.assertEqual(len(body), entry["size"])
                self.assertEqual(hashlib.sha256(body).hexdigest(), entry["sha256"])
        self.assertEqual(self.store.get(self.project)["revision"], approved["revision"])
        self.assertEqual(self.export.call_count, 1)

    def test_external_subtitle_drift_is_reconstructed_only_with_original_digest(self):
        self.post("/run", self.preview()["plan"])
        done = self.wait_for_run()
        original = self.post("/delivery-check", {"revision": done["revision"]})
        delivery = done["outputs"]["video_integration"]
        file = media_path(self.root, self.project, delivery["subtitle_key"])
        expected = file.read_bytes()
        file.write_bytes(b"changed")
        self.assertEqual(self.client.get(self.path + "/delivery-package", params={
            "revision": done["revision"], "receipt": original["receipt"]}).status_code, 409)
        report, response = self.package(done)
        self.assertEqual(report["files"][1]["source"], "timeline")
        self.assertEqual(file.read_bytes(), b"changed")
        with ZipFile(io.BytesIO(response.content)) as package:
            self.assertEqual(package.read("subtitles.srt"), expected)
        file.unlink()
        self.assertTrue(self.package(done)[0]["ready"])
        self.assertFalse(file.exists())
        state = self.store.get(self.project)
        state["outputs"]["video_integration"]["subtitle_sha256"] = "f" * 64
        state["valid"]["asset_management"] = []
        state = self.store.save(state, "字幕记录异常")
        report, _ = self.package(state, 422)
        self.assertFalse(report["ready"])
        self.assertTrue(any(r["key"] == "subtitles" and r["status"] == "failed" for r in report["checks"]))
        self.assertEqual(self.export.call_count, 1)

    def test_refuse_mock_stale_cut_rejected_or_changed_movie_and_skip_absent_subtitles(self):
        self.post("/run", self.preview(caption="")["plan"])
        state = self.wait_for_run()
        report, response = self.package(state)
        self.assertEqual(len(report["files"]), 1)
        with ZipFile(io.BytesIO(response.content)) as package:
            self.assertEqual(set(package.namelist()), {"movie.mp4", "delivery.json"})
        state = self.post("/review", dict(revision=state["revision"], target="video_integration",
                                          scene_index=0, verdict="rejected", note="需要返修"))
        report, _ = self.package(state, 422)
        self.assertEqual(report["verdict"], "rejected")
        cleared = self.post("/review", dict(revision=state["revision"], target="video_integration",
                                            scene_index=0, verdict="clear"))
        self.assertTrue(self.package(cleared)[0]["ready"])
        current = self.store.get(self.project)
        stale = deepcopy(current)
        stale["outputs"]["timeline"][0]["start"] = .5
        stale = self.store.save(stale, "时间线和剪辑内容不符")
        self.assertFalse(self.package(stale, 422)[0]["ready"])
        current["revision"] = stale["revision"]
        reset = self.store.save(current, "恢复时间线")
        file = media_path(self.root, self.project, current["outputs"]["video_integration"]["video_key"])
        file.write_bytes(b"x" * file.stat().st_size)
        self.assertFalse(self.package(reset, 422)[0]["ready"])
        self.assertEqual(self.export.call_count, 1)

    def test_manifest_cannot_be_mistaken_for_a_delivery_and_never_launches_export(self):
        self.post("/run", self.plan("先看剪辑清单")["plan"])
        state = self.wait_for_run()
        report, _ = self.package(state, 422)
        self.assertFalse(report["ready"])
        self.assertEqual(report["files"], [])
        self.assertIn("剪辑清单", report["checks"][0]["detail"])
        self.export.assert_not_called()
