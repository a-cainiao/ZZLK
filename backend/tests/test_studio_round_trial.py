"""An execution round is a set of immutable inputs, including parallel work."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_studio_integration as fixtures
from tools.production import TOOLS
from services.project_media import media_path


class RoundTrialTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        for func in ("requests.sessions.Session.request", "services.project_media.render_local",
                     "services.project_media.synthesize_narration", "agents.director._suggest"):
            guard = self.enterContext(patch(func, side_effect=AssertionError("offline only")))
            self.addCleanup(guard.assert_not_called)

    def trial(self, state, number, status=200):
        return self.post(f"/rounds/{number}/trial", dict(revision=state["revision"],
                                                        task_id=state["director_task"]["id"]), status)

    def test_one_round_reuses_each_real_input_not_the_offline_output_or_later_memory(self):
        state = self.post("/chat", dict(revision=0, message="记住：暖色画面"))["project"]
        first = self.plan("执行全流程，在第 5 步后暂停", state["revision"])["plan"]
        self.post("/run", first)
        paused = self.wait_for_run("paused")
        state = self.post("/chat", dict(revision=paused["revision"], message="记住：保留钟声"))["project"]
        before = self.store.get(state["id"])
        original = state["outputs"]["outline_gen"]
        with patch.dict(TOOLS, outline_gen=lambda _: "不同的大纲"), \
                patch("services.studio_runtime.StudioRuntime.claim", side_effect=AssertionError("no dispatch")), \
                patch("services.studio_runtime.StudioRuntime.reap", side_effect=AssertionError("no writes")):
            report = self.trial(state, 1)
        self.assertEqual(report["historical"]["round"], 1)
        self.assertEqual(report["historical"]["start_revision"], first["revision"])
        self.assertEqual(list(report["after_pause"]), self.nodes[5:])
        self.assertEqual([r["node"] for r in report["steps"]], self.nodes[:5])
        self.assertTrue(report["passed"])
        outline, story = report["steps"][1:3]
        self.assertEqual(outline["reference"]["output"], original)
        self.assertEqual(outline["reference"]["comparison"], "changed")
        self.assertEqual(story["reference"]["comparison"], "same")
        self.assertEqual(story["inputs"]["outline_gen"], original)
        self.assertEqual(story["inputs"]["_memory"], ["暖色画面"])
        self.assertNotIn("confirmation", report)
        self.assertEqual(self.store.get(state["id"]), before)
        self.trial(paused, 1, 409)
        self.trial(state, 0, 422)
        self.trial(state, 2, 422)
        self.post("/rounds/1/trial", dict(revision=state["revision"], task_id="f"*32), 409)

    def test_select_round_via_chat_after_completion_and_preserve_shot_holdback(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        state = self.wait_for_run("paused")
        self.post("/run", self.plan("只继续第 2 镜的第 10、11 步", state["revision"])["plan"])
        partial = self.wait_for_run("paused")
        self.post("/run", self.plan("继续", partial["revision"])["plan"])
        done = self.wait_for_run()
        before = self.store.get(done["id"])
        for command in ("离线试跑第 2 轮", "离线复测第二轮"):
            report = self.post("/chat", dict(revision=done["revision"], message=command, use_llm=True,
                                             selected_shots=[1], selected_nodes=["brief"]))["plan_trial"]
            self.assertEqual([(r["node"],r["scope"]) for r in report["steps"]], [("voiceover",[2]),("subtitles",[2])])
            self.assertEqual(report["held"]["voiceover"], [1,3])
            self.assertEqual(report["steps"][0]["reference"]["comparison"], "records")
            self.assertEqual(report["steps"][1]["reference"]["comparison"], "same")
        third = self.trial(done, 3)
        self.assertTrue(third["passed"])
        self.assertEqual([row["node"] for row in third["steps"]].count("voiceover"), 1)
        for r in third["steps"]:
            self.assertNotIn("_project", r["inputs"])
            traces = [row for row in done["logs"] if row["revision"] == r["reference"]["revision"]]
            self.assertEqual(r["reference"]["input_revision"], traces[0]["input_revision"])
        self.assertEqual(self.store.get(done["id"]), before)
        with self.store.runtime.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM studio_trials").fetchone()[0], 0)

    def test_previously_failed_assignment_is_tested_but_never_started_work_is_excluded(self):
        def failed(_):
            raise ValueError("离线构思失败")
        with patch.dict(TOOLS, outline_gen=failed):
            self.post("/run", self.plan("先做分镜")["plan"])
            state = self.wait_for_run("failed")
        result = self.trial(state, 1)
        self.assertEqual([r["node"] for r in result["steps"]], ["brief", "outline_gen"])
        self.assertTrue(result["passed"])
        self.assertEqual(result["steps"][-1]["reference"]["comparison"], "failed")
        self.assertIsNone(result["steps"][-1]["reference"]["output"])
        self.assertIn("离线构思失败", result["steps"][-1]["reference"]["detail"])
        self.assertEqual(list(result["historical"]["omitted"]), ["story_gen","key_elements","storyboard"])
        with patch.dict(TOOLS, brief=failed):
            other = self.trial(state, 1)
        self.assertFalse(other["passed"])
        self.assertEqual([r["status"] for r in other["steps"]], ["failed", "success"])
        self.assertEqual(self.client.get(self.path).json()["run"], state["run"])

    def test_replay_exposes_drift_and_never_uses_live_files_to_execute_the_step(self):
        from harness import experiments

        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        original = experiments.digest_file

        def changed(path):
            return "outdated" if path.name == "outline_gen.md" else original(path)

        with patch.object(experiments, "digest_file", side_effect=changed):
            report = self.trial(state, 1)
        warned = [r["node"] for r in report["steps"] if r["reference"]["notes"]]
        self.assertEqual(warned, ["outline_gen"])
        self.assertIn("提示词已更新", report["steps"][1]["reference"]["notes"][0])
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/2?revision={state['revision']}",
                                        files={"file": ("original.mp4", b"LOCAL")})
        self.assertEqual(response.status_code, 200, response.text)
        state = response.json()
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", self.plan("第 2 镜只调试第 9 步", state["revision"])["plan"])
            state = self.wait_for_run()
        filename = state["outputs"]["video_generation"][0]["video_url"].split("//")[1]
        path = media_path(self.store.path.parent, state["id"], filename)
        before = self.store.get(state["id"])
        with patch("services.studio_review.inspect_clip", side_effect=AssertionError("metadata only")):
            self.assertFalse(self.trial(state, 1)["steps"][0]["reference"]["notes"])
            path.write_bytes(b"OTHER")
            row = self.trial(state, 1)["steps"][0]
            self.assertIn("校验值已变化", "".join(row["reference"]["notes"]))
            self.assertEqual(row["output"][0]["file_status"], "unchecked")
            path.unlink()
            row = self.trial(state, 1)["steps"][0]
            self.assertIn("历史文件缺失", row["reference"]["notes"])
            self.assertEqual(row["reference"]["output"][0]["file_status"], "passed")
        self.assertEqual(self.store.get(state["id"]), before)

    def test_deferred_delivery_remains_visible(self):
        self.post("/run", self.plan("自动配音，禁止生成视频，自动导出 MP4")["plan"])
        state = self.wait_for_run("paused")
        report = self.trial(state, 1)
        self.assertEqual(report["deferred"], state["director_task"]["deferred"])
        self.assertIn("video_integration", report["deferred"])
        self.assertTrue(report["blockers"])

    def test_per_shot_auditions_are_isolated(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture):
            self.post("/run", self.plan("试听所有镜头的旁白", state["revision"])["plan"])
            state = self.wait_for_run()
        report = self.trial(state, 1)
        voices = [r for r in report["steps"] if r["node"] == "voiceover"]
        self.assertEqual([r["scope"] for r in voices], [[1], [2], [3]])
        for row in voices:
            self.assertEqual(row["reference"]["comparison"], "records")
            self.assertTrue(row["output"][0]["audio_url"].startswith("mock://"))
            self.assertTrue(row["reference"]["output"][0]["audio_url"].startswith("studio-speech://"))
            self.assertTrue(row["reference"]["notes"])
