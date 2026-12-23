"""Exercise local file recovery without any external media requests."""
from __future__ import annotations

import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import test_studio_integration as fixtures


class ProjectFileTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.studio = studio.studio
        self.root = self.studio.store.path.parent
        self.project = self.initial["id"]
        calls = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("offline")))
        self.addCleanup(calls.assert_not_called)

    def submit(self, text, state=None):
        self.post("/run", self.plan(text, (state or self.initial)["revision"])["plan"])
        return self.wait_for_run()

    def check(self, state):
        return self.post("/files/check", {"revision": state["revision"]})

    def restore(self, report, issue, data, status=200, filename="source.mp4"):
        items = issue if isinstance(issue, list) else [issue]
        selection = dict(revision=report["revision"],
                         items=[dict(name=row["name"], receipt=row["receipt"]) for row in items])
        response = self.client.post(self.path + "/files/restore",
                                    data={"selection": json.dumps(selection)},
                                    files={"file": (filename, data)})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def bundle(self, state):
        response = self.client.get(self.path + "/bundle?revision=" + str(state["revision"]))
        self.assertEqual(response.status_code, 200)
        return response.content

    def with_clip(self):
        state = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            result = self.client.post(f"{self.path}/footage/2?revision={state['revision']}",
                                      files={"file": ("local.mp4", b"original")})
        self.assertEqual(result.status_code, 200, result.text)
        state = result.json()
        key = state["outputs"]["video_generation"][0]["video_url"].split("://")[1]
        return state, self.root / "footage" / self.project / key

    def test_same_size_change_blocks_playback_and_restore_rechecks_current_bytes(self):
        state, clip = self.with_clip()
        state = self.post("/lock", dict(revision=state["revision"], node="video_generation", scene_index=2, locked=True))
        good = self.check(state)
        self.assertEqual((good["count"], good["verified"], good["total_bytes"], good["issues"]), (1, 1, 8, []))
        clip.write_bytes(b"modified")
        review = self.client.get(self.path).json()["review"]
        self.assertNotIn(2, review["local_clips"])
        self.assertEqual(review["unavailable_clips"], [2])
        self.assertTrue(any("第 2 镜原片" in warning for warning in review["warnings"]))
        self.assertEqual(self.client.get(self.path + "/media/" + clip.name).status_code, 409)
        self.post("/playback/" + clip.name, {}, status=422)
        report = self.post("/chat", dict(revision=state["revision"], message="请帮我检查一下工程文件", use_llm=True))["files"]
        self.assertEqual(report, self.check(state))
        issue, = report["issues"]
        self.assertEqual((issue["label"], issue["status"]), ("第 2 镜原片", "changed"))
        self.restore(report, issue, b"not-same", 422)
        self.assertEqual(clip.read_bytes(), b"modified")
        self.assertEqual(self.studio.store.get(self.project)["revision"], state["revision"])
        clip.write_bytes(b"changed!")
        self.restore(report, issue, b"original", 409)
        fresh = self.check(state)
        result = self.restore(fresh, fresh["issues"][0], b"original")
        self.assertEqual(clip.read_bytes(), b"original")
        backup, = clip.parent.glob("*.bak")
        self.assertEqual(backup.read_bytes(), b"changed!")
        self.assertEqual(self.check(result)["issues"], [])
        self.assertEqual(result["review"]["unavailable_clips"], [])
        self.assertEqual(result["review"]["local_clips"], [2])
        self.assertEqual(result["revision"], state["revision"] + 1)
        for key in ("locks", "valid", "outputs", "run", "director_task"):
            self.assertEqual(result[key], state[key])
        self.restore(fresh, fresh["issues"][0], b"original", 409)
        self.assertEqual(self.client.get(self.path + "/usage").json()["operations"], [])

    def test_repaired_source_returns_to_pending_qc_without_replacing_audio_or_task(self):
        state, clip = self.with_clip()
        take = state["outputs"]["video_generation"][0]
        cut = dict(scene_index=2, version_id=take["version_id"], clip_in=0, duration=3)
        state = self.post("/edit-decision", dict(revision=state["revision"], cuts=[cut]))
        state = self.post("/lock", dict(revision=state["revision"], node="video_generation", scene_index=2, locked=True))
        clip.write_bytes(b"modified")
        with patch("services.project_media.render_local", side_effect=AssertionError("unexpected export")):
            self.post("/run", self.plan("禁止生成视频，自动导出 MP4", state["revision"])["plan"])
            stopped = self.wait_for_run("paused")
        self.assertEqual(stopped["outputs"]["quality_check"][0]["file_status"], "failed")
        self.assertIn(2, stopped["run"]["remaining"]["quality_check"])
        audit = self.check(stopped)
        restored = self.restore(audit, audit["issues"][0], b"original")
        self.assertNotIn(2, restored["valid"]["quality_check"])
        self.assertEqual(restored["director_task"]["id"], stopped["director_task"]["id"])
        self.assertEqual(restored["locks"]["video_generation"], [2])
        self.assertEqual(restored["outputs"]["video_generation"][0], take)
        resume = self.plan("继续", restored["revision"])
        self.assertEqual(resume["scopes"], dict(quality_check=[2], timeline=[0], video_integration=[0], asset_management=[0]))
        self.assertFalse(resume["goal"]["blockers"])

        def render(files, target, **options):
            self.assertEqual(files[0].read_bytes(), b"original")
            target.write_bytes(b"local cut")
            return dict(duration_seconds=3)

        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.project_media.render_local", side_effect=render):
            self.post("/run", resume["plan"])
            done = self.wait_for_run()
        for step in ("voiceover", "subtitles", "video_generation"):
            self.assertEqual(stopped["outputs"][step], done["outputs"][step])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertTrue(done["director_task"]["findings"][-1]["resolved"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_missing_approved_movie_can_be_returned_from_zip_without_rendering_again(self):
        state, clip = self.with_clip()
        take = state["outputs"]["video_generation"][0]
        cut = dict(scene_index=2, version_id=take["version_id"], clip_in=0, duration=3)
        state = self.post("/edit-decision", dict(revision=state["revision"], cuts=[cut]))

        def render(files, target, **options):
            target.write_bytes(b"verified")
            target.with_suffix(".srt").write_bytes(b"captions")
            return dict(duration_seconds=3)

        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.project_media.render_local", side_effect=render) as export:
            state = self.submit("禁止生成视频，自动导出 720p MP4", state)
            state = self.post("/review", dict(revision=state["revision"], target="video_integration",
                                               scene_index=0, verdict="approved"))
            backup = self.bundle(state)
            delivery = state["outputs"]["video_integration"]
            movie = clip.with_name(delivery["video_key"])
            movie.unlink()
            self.assertEqual(self.client.get(self.path).json()["director_task"]["status"], "waiting_input")
            report = self.check(state)
            issue, = report["issues"]
            self.assertEqual((issue["label"], issue["status"]), ("成片文件", "missing"))
            restored = self.restore(report, issue, backup, filename="project.zip")
            self.assertEqual(export.call_count, 1)
            self.assertEqual(movie.read_bytes(), b"verified")
            for key in ("run", "director_task", "reviews", "valid", "outputs"):
                self.assertEqual(restored[key], state[key])
            self.assertFalse(self.check(restored)["issues"])
            if delivery["subtitle_key"]:
                captions = movie.with_suffix(".srt")
                captions.write_bytes(b"replaced")
                self.assertEqual(self.client.get(self.path + "/media/" + captions.name).status_code, 409)
                report = self.check(restored)
                issue, = report["issues"]
                self.assertEqual((issue["label"], issue["status"]), ("成片字幕", "changed"))
                self.restore(report, issue, backup, filename="old.zip")
                self.assertEqual(captions.read_bytes(), b"captions")

    def test_only_current_inventory_and_original_digest_authorize_repair(self):
        state, clip = self.with_clip()
        clip.unlink()
        report = self.check(state)
        issue, = report["issues"]
        self.restore(report, {**issue, "name": "../other.mp4"}, b"original", 422)
        self.restore(report, {**issue, "receipt": "0" * 64}, b"original", 409)
        self.restore(report, issue, b"broken", 422, "incomplete.zip")
        tampered = io.BytesIO()
        with ZipFile(tampered, "w") as z:
            z.writestr("studio.json", "{}")
            z.writestr(issue["name"], b"modified")
        self.restore(report, issue, tampered.getvalue(), 422, "tampered.zip")
        with self.studio.runtime.recovery_lease(self.project):
            self.restore(report, issue, b"original", 409)
        self.assertFalse(clip.exists())
        self.assertEqual(self.studio.store.get(self.project)["revision"], report["revision"])
        self.restore(report, issue, b"original")
        self.assertEqual(clip.read_bytes(), b"original")

    def test_selected_files_from_one_zip_rollback_writes_and_keep_unselected_items(self):
        state, clip = self.with_clip()
        before_frame = self.bundle(state)
        key = fixtures.StudioIntegrationTests.upload_test_image(self)
        state = self.post("/frames", dict(revision=state["revision"], scene_index=1, first=key))
        frame = self.root / "references" / self.project / key
        original = frame.read_bytes()
        backup = self.bundle(state)
        clip.write_bytes(b"modified")
        frame.unlink()
        report = self.check(state)
        items = report["issues"]
        self.assertEqual([i["status"] for i in items], ["changed", "missing"])
        self.restore(report, items, before_frame, 422, "old.zip")
        self.restore(report, items, backup, 422, "not-archive.mp4")
        self.restore(report, items * 2, backup, 422, "backup.zip")
        self.assertFalse(frame.exists())
        self.assertEqual(clip.read_bytes(), b"modified")
        original_move = Path.replace

        def fail_second(path, target):
            if target == frame:
                raise PermissionError("in use")
            return original_move(path, target)

        with patch.object(Path, "replace", fail_second):
            self.restore(report, items, backup, 422, "backup.zip")
        self.assertFalse(frame.exists())
        self.assertFalse(list(clip.parent.glob("*.bak")))
        self.assertEqual(clip.read_bytes(), b"modified")
        self.assertEqual(self.check(state), report)
        self.assertEqual(self.studio.store.get(self.project)["revision"], state["revision"])
        restored = self.restore(report, items, backup, filename="backup.zip")
        self.assertEqual(restored["revision"], state["revision"] + 1)
        self.assertEqual(restored["outputs"], state["outputs"])
        self.assertEqual(frame.read_bytes(), original)
        self.assertEqual(clip.read_bytes(), b"original")
        self.assertEqual(self.check(restored)["verified"], 2)
        self.assertEqual(len(list(clip.parent.glob("*.bak"))), 1)
        clip.unlink()
        frame.unlink()
        report = self.check(restored)
        partial = self.restore(report, report["issues"][:1], backup, filename="backup.zip")
        self.assertEqual(clip.read_bytes(), b"original")
        self.assertFalse(frame.exists())
        self.assertEqual([i["name"] for i in self.check(partial)["issues"]], ["references/" + key])

    def test_reference_verified_against_filename_and_audited_once(self):
        state = self.submit("先做分镜")
        key = fixtures.StudioIntegrationTests.upload_test_image(self)
        state = self.post("/frames", dict(revision=state["revision"], scene_index=1, first=key))
        path = self.root / "references" / self.project / key
        original = path.read_bytes()
        path.write_bytes(b"x" * len(original))
        self.assertEqual(self.client.get(self.path + "/images/" + key).status_code, 409)
        report = self.check(state)
        self.assertEqual(report["count"], 1)
        issue, = report["issues"]
        self.assertEqual((issue["label"], issue["sha256"]), ("参考图", path.stem))
        state = self.restore(report, issue, original, filename="test.png")
        self.assertEqual(self.check(state)["verified"], 1)
        self.assertEqual(self.client.get(self.path + "/images/" + key).content, original)
