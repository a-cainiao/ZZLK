"""One explicitly authorized local delivery can start on the last input event."""
from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import test_studio_integration as fixtures


class AutoDeliveryTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.studio = studio.studio
        self.project = self.initial["id"]
        network = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("offline")))
        self.addCleanup(network.assert_not_called)
        info = SimpleNamespace(width=720, height=1280, duration=8, has_audio=True)
        for module in ("project_media", "studio_review", "studio_choices"):
            self.enterContext(patch(f"services.{module}.inspect_clip", return_value=info))
        self.enterContext(patch("tools.production.check_clip", fixtures.checked_fixture))
        self.render = self.enterContext(patch("services.project_media.render_local", side_effect=self.export))

    @staticmethod
    def export(files, target, **options):
        target.write_bytes(b"offline movie")
        return dict(duration_seconds=sum(duration for _, duration in options["cuts"]))

    def current(self):
        return self.client.get(self.path).json()

    def begin(self, review=False, audio="source", instruction=""):
        self.post("/run", dict(revision=0, nodes=self.nodes[:5],
                               settings=dict(scene_count=2, duration_seconds=10, audio_mode=audio)))
        state = self.wait_for_run()
        message = "禁止生成视频，" + instruction + "自动导出 720p MP4" + ("，先人工审片" if review else "")
        plan = self.plan(message, state["revision"])["plan"]
        self.post("/run", dict(plan, goal_limits=dict(text_requests=0, images=0, videos=0)))
        paused = self.wait_for_run("paused")
        self.assertEqual(paused["director_task"]["status"], "waiting_input")
        self.assertEqual(paused["auto_delivery"]["enabled"], False)
        return paused

    def enable(self, state, enabled=True, status=200):
        return self.post("/auto-delivery", dict(revision=state["revision"], enabled=enabled,
                                                receipt=state["auto_delivery"]["receipt"]), status=status)

    def upload(self, state, scene):
        response = self.client.post(f"{self.path}/footage/{scene}?revision={state['revision']}",
                                    files={"file": ("take.mp4", f"source {scene}".encode())})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def approve(self, state, scene, verdict="approved"):
        return self.post("/review", dict(revision=state["revision"], target="video_generation", scene_index=scene,
                                         verdict=verdict, note="片段审阅"))

    def test_wait_for_last_approval_across_reload_then_finish_once_and_record_authorization(self):
        from services.studio_store import StudioStore
        state = self.begin(review=True)
        offered = self.post("/chat", dict(revision=state["revision"], message="素材齐备后自动交付一版"))
        self.assertEqual(offered["auto_delivery"], state["auto_delivery"])
        self.assertEqual(state["revision"], self.current()["revision"])
        self.assertEqual(offered["auto_delivery"]["shots"], [1, 2])
        self.assertTrue(offered["auto_delivery"]["review"])
        self.assertEqual(offered["auto_delivery"]["resolution"], "720p")
        self.post("/auto-delivery", dict(revision=state["revision"], enabled=True, receipt="0" * 64), 409)
        armed = self.enable(state)
        self.enable(state, status=409)
        first = self.upload(armed, 1)
        self.assertTrue(first["auto_delivery"]["enabled"])
        self.assertIn("第 2 镜", first["director_task"]["detail"])
        self.assertTrue(StudioStore(self.studio.store.path).get(self.project)["run"]["auto_delivery"])
        reviewed = self.approve(self.current(), 1)
        second = self.upload(reviewed, 2)
        self.assertTrue(second["auto_delivery"]["enabled"])
        self.assertIn("等待人工审片通过第 2 镜", second["director_task"]["detail"])
        self.assertEqual(self.current()["revision"], second["revision"])
        self.render.assert_not_called()
        started = self.approve(second, 2)
        self.assertEqual(started["run"]["status"], "running")
        self.assertIsNone(started["auto_delivery"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], state["director_task"]["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        attempt = done["director_task"]["attempts"][-1]
        self.assertEqual(attempt["auto_delivery_revision"], armed["revision"])
        self.assertEqual(attempt["scopes"], dict(quality_check=[1,2], timeline=[0], video_integration=[0], asset_management=[0]))
        self.assertFalse(done["run"]["plan"]["use_llm"] or done["run"]["real_media"])
        self.assertEqual(done["run"]["ceilings"], state["run"]["ceilings"])
        self.assertEqual(done["outputs"]["video_integration"]["resolution"], "720p")
        self.assertEqual(done["outputs"]["asset_management"]["acceptance"]["status"], "unchecked")
        self.assertEqual(self.current()["revision"], done["revision"])
        self.render.assert_called_once()
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def matched(self):
        armed = self.enable(self.begin())
        upload = self.client.post(f"{self.path}/asset-clips/import?revision={armed['revision']}",
                                  files=[("files", ("one.mp4", b"1")), ("files", ("two.mp4", b"2"))])
        self.assertEqual(upload.status_code, 200, upload.text)
        state = upload.json()
        self.assertTrue(state["auto_delivery"]["enabled"])
        match = self.post("/asset-clips/match", dict(revision=state["revision"]))
        self.assertEqual(len(match["items"]), 2)
        self.render.assert_not_called()
        items = [{k: row[k] for k in ("scene_index", "clip_id", "offset", "receipt")} for row in match["items"]]
        return state, items

    def test_candidate_upload_does_not_start_but_explicit_adoption_does(self):
        state, items = self.matched()
        result = self.post("/asset-clips/adopt-batch", dict(revision=state["revision"], items=items))
        self.assertEqual(result["run"]["status"], "running")
        done = self.wait_for_run()
        self.render.assert_called_once()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_adopt_and_preview_replaces_automatic_delivery_in_one_write(self):
        state, items = self.matched()
        chosen = self.post("/asset-clips/adopt-batch?manual=true", dict(revision=state["revision"], items=items))
        self.assertEqual(chosen["valid"]["video_generation"], [1, 2])
        self.assertEqual(chosen["revision"], state["revision"] + 1)
        self.assertFalse(chosen["run"].get("auto_delivery"))
        self.assertIsNone(chosen["auto_delivery"])
        self.assertEqual(chosen["run"]["status"], "paused")
        self.assertFalse(self.plan("继续", chosen["revision"])["goal"]["blockers"])
        self.render.assert_not_called()

    def test_grant_spent_before_dispatch_even_if_the_service_exits(self):
        state = self.upload(self.enable(self.begin()), 1)
        # The input commit succeeds but the service exits before a new run is started.
        with patch.object(self.studio, "start", side_effect=RuntimeError("simulated interruption")):
            with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
                self.upload(state, 2)
        saved = self.current()
        self.assertEqual(saved["valid"]["video_generation"], [1, 2])
        self.assertFalse(saved["run"].get("auto_delivery"))
        again = self.upload(saved, 1)
        self.assertEqual(again["run"]["status"], "paused")
        self.assertEqual(len(again["director_task"]["attempts"]), 1)
        self.render.assert_not_called()

    def test_concurrent_final_approvals_dispatch_only_once(self):
        state = self.enable(self.begin(review=True))
        waiting = self.approve(self.upload(self.upload(state, 1), 2), 1)
        before = self.studio.writable
        barrier = Barrier(2, timeout=8)
        def together(project, revision):
            result = before(project, revision)
            if revision == waiting["revision"]:
                barrier.wait()
            return result
        def submit(_):
            return self.client.post(self.path + "/review", json=dict(
                revision=waiting["revision"], target="video_generation", scene_index=2, verdict="approved")).status_code
        with patch.object(self.studio, "writable", side_effect=together), ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit, range(2))), [200, 409])
        done = self.wait_for_run()
        self.assertEqual(len(done["reviews"]), 2)
        self.assertEqual(len(done["director_task"]["attempts"]), 2)
        self.render.assert_called_once()

    def test_approval_keeps_the_actual_auditions_without_synthesizing_again(self):
        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture) as voice:
            state = self.enable(self.begin(audio="narration", instruction="旁白先试听定版，再"))
            self.assertTrue(state["auto_delivery"]["voice_review"])
            self.assertEqual(voice.call_count, 2)
            versions = [v["audio_url"] for v in state["outputs"]["voiceover"]]
            state = self.upload(self.upload(state, 2), 1)
            for i in (1, 2):
                self.assertTrue(state["auto_delivery"]["enabled"])
                self.render.assert_not_called()
                state = self.post("/review", dict(revision=state["revision"], target="voiceover",
                                                  scene_index=i, verdict="approved"))
            self.assertEqual(state["run"]["status"], "running")
            done = self.wait_for_run()
            self.assertEqual(voice.call_count, 2)
        self.assertEqual([done["voice_approvals"][str(i)]["audio"] for i in (1, 2)], versions)
        self.render.assert_called_once()

    def test_missing_music_waits_for_the_import_and_preserves_the_mix(self):
        state = self.enable(self.begin(audio="music"))
        state = self.upload(self.upload(state, 1), 2)
        self.assertTrue(state["auto_delivery"]["enabled"])
        self.assertIn("背景音乐", state["director_task"]["detail"])
        self.render.assert_not_called()
        with patch("services.project_media.inspect_music", return_value=12):
            upload = self.client.post(f"{self.path}/music?revision={state['revision']}",
                                      files={"file": ("music.wav", b"soundtrack")})
            self.assertEqual(upload.status_code, 200, upload.text)
            done = self.wait_for_run()
        movie = done["outputs"]["video_integration"]
        self.assertEqual(movie["audio_mode"], "仅背景音乐")
        self.assertEqual(movie["music_key"], done["settings"]["music_key"])
        self.assertEqual(self.render.call_args.kwargs["audio"].name, movie["music_key"])
        self.assertTrue(self.render.call_args.kwargs["loop_audio"])
        self.render.assert_called_once()

    def test_reject_cancel_restore_and_unrelated_edit_never_auto_dispatch(self):
        state = self.begin(review=True)
        armed = self.enable(state)
        one = self.upload(armed, 1)
        cancelled = self.enable(one, False)
        self.assertFalse(cancelled["auto_delivery"]["enabled"])
        two = self.upload(cancelled, 2)
        self.assertFalse(two["auto_delivery"]["enabled"])
        again = self.enable(two)
        rejected = self.approve(again, 2, "rejected")
        self.assertFalse(rejected["auto_delivery"]["enabled"])
        self.approve(self.approve(rejected, 2), 1)
        self.assertEqual(self.current()["run"]["status"], "paused")
        self.render.assert_not_called()
        self.assertIsNone(self.current()["auto_delivery"])
        self.post("/chat", dict(revision=self.current()["revision"], message="不要自动交付"), 422)
        restored = self.post("/restore/" + str(armed["revision"]), dict(revision=self.current()["revision"]))
        self.assertIsNone(restored["auto_delivery"])
        self.assertIsNone(restored["run"])

    def test_director_does_not_cross_a_debug_stop_or_dispatch_on_an_unrelated_change(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        state = self.wait_for_run("paused")
        self.assertIsNone(state["auto_delivery"])
        self.post("/chat", dict(revision=state["revision"], message="就绪后自动交付"), 422)
        plan = self.plan("禁止生成视频，自动导出 720p MP4", state["revision"])
        self.post("/run", plan["plan"])
        armed = self.enable(self.wait_for_run("paused"))
        changed = self.post("/chat", dict(revision=armed["revision"], message="记住：第 2 镜：蓝色"))
        self.assertFalse(changed["project"]["auto_delivery"]["enabled"])
        self.render.assert_not_called()

    def test_failed_export_is_not_rearmed_or_retried(self):
        state = self.enable(self.begin())
        self.render.side_effect = ValueError("本地导出异常")
        self.upload(self.upload(state, 1), 2)
        failed = self.wait_for_run("failed")
        self.assertIsNone(failed["auto_delivery"])
        self.assertFalse(self.current()["run"].get("auto_delivery"))
        self.assertEqual(self.current()["director_task"]["status"], "failed")
        self.render.assert_called_once()

    def test_status_questions_keep_the_permission_and_never_start_the_run(self):
        waiting = self.begin()
        proposal = self.post("/chat", dict(revision=waiting["revision"], message="开启一次自动交付"))
        self.assertFalse(proposal["auto_delivery"]["enabled"])
        state = self.enable(waiting)
        granted = state["revision"]
        for question in ("查看导演任务进度", "还缺哪些原片？", "自动交付开了吗？", "为什么暂停了？"):
            state = self.post("/chat", dict(revision=state["revision"], message=question))["project"]
            self.assertEqual(state["auto_delivery"]["granted_at"], granted)
            self.assertIn("已开启一次自动交付", state["history"][-1]["content"])
            self.assertEqual(state["run"]["status"], "paused")
        self.render.assert_not_called()
        self.upload(self.upload(state, 1), 2)
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["attempts"][-1]["auto_delivery_revision"], granted)
        self.render.assert_called_once()

    def test_new_constraint_on_status_message_does_not_preserve_permission(self):
        state = self.enable(self.begin())
        changed = self.post("/chat", dict(revision=state["revision"], message="还缺哪些原片？先不要导出"))["project"]
        self.assertFalse(changed["auto_delivery"]["enabled"])
        self.assertEqual(self.upload(self.upload(changed, 1), 2)["run"]["status"], "paused")
        self.render.assert_not_called()
