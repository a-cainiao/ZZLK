"""Offline debug runs must not take ownership of a live production checkpoint."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import test_studio_integration as fixtures
from agents import specialist
from graphs.studio import DEPS
from tools.production import TOOLS


class PlanTrialTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        for target in ("requests.sessions.Session.request", "services.project_media.render_local",
                       "services.project_media.synthesize_narration", "agents.director._suggest",
                       "services.studio_review.inspect_clip"):
            call = self.enterContext(patch(target, side_effect=AssertionError("offline trial")))
            self.addCleanup(call.assert_not_called)

    def snapshot(self):
        project = self.initial["id"]
        with self.store.runtime.db() as db:
            tables = {name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0] for name in (
                "studio_slots", "studio_dispatch", "studio_trials", "studio_leases", "media_operations")}
        return self.store.get(project), self.store.versions(project), tables

    def test_full_trial_chains_intermediate_results_without_persisting_or_spending(self):
        initial = self.snapshot()
        plan = dict(revision=0, settings=self.initial["settings"], nodes=list(DEPS), use_llm=True, local_speech=True)
        with patch.object(specialist, "text_profile", wraps=specialist.text_profile) as profile:
            report = self.post("/trial-plan", plan)
        self.assertTrue(profile.called)
        self.assertTrue(all(args.args == (False,) for args in profile.call_args_list))
        self.assertEqual(self.snapshot(), initial)
        self.assertTrue(report["passed"])
        self.assertEqual([r["node"] for r in report["steps"]], list(DEPS))
        by = {r["node"]: r for r in report["steps"]}
        self.assertEqual(by["story_gen"]["inputs"]["outline_gen"], by["outline_gen"]["output"])
        self.assertEqual(by["storyboard"]["scope"], [1, 2, 3])
        self.assertTrue(by["generate_ref_images"]["output"][0]["first_frame_url"].startswith("mock://"))
        self.assertTrue(by["video_generation"]["output"][0]["video_url"].startswith("mock://"))
        self.assertTrue(by["video_integration"]["output"]["simulated"])
        self.assertEqual(by["asset_management"]["output"]["acceptance"]["status"], "manifest")
        self.assertFalse(any("_project" in r["inputs"] for r in report["steps"]))
        self.assertNotIn("confirmation", report)

    def test_chargeable_selection_has_no_dispatch_authority_in_a_trial(self):
        initial = self.snapshot()
        plan = dict(revision=0, settings=dict(self.initial["settings"], frame_mode="first_frame_only"),
                    nodes=list(DEPS)[:8], scene_indexes=[2], real_images=True, real_video=True)
        with patch("services.studio_generation.media_capabilities", return_value=dict(images=1, videos=1)), \
                patch("services.studio_generation.image_model", return_value="mock"), \
                patch("services.studio_runtime.StudioRuntime.claim", side_effect=AssertionError("no reservation")):
            quoted = self.post("/preview", plan)
            self.assertTrue(quoted["real_media"] and quoted["confirmation"], quoted["errors"])
            with patch("harness.studio.sign_preview", side_effect=AssertionError("no signing")), \
                    patch("services.studio_runtime.StudioRuntime.reap", side_effect=AssertionError("read only")):
                trial = self.post("/trial-plan", quoted["plan"])
        self.assertTrue(trial["passed"])
        self.assertNotIn("confirmation", trial)
        self.assertEqual(trial["steps"][-1]["scope"], [2])
        self.assertTrue(trial["steps"][-1]["output"][0]["video_url"].startswith("mock://"))
        self.assertEqual(self.snapshot(), initial)

    def test_budget_and_provider_errors_block_submission_but_not_read_only_diagnostics(self):
        plan = dict(revision=0, settings=self.initial["settings"], nodes=list(DEPS)[:8],
                    scene_indexes=[2], real_images=True, real_video=True,
                    goal_limits=dict(images=0, videos=0, text_requests=0), use_llm=True)
        initial = self.snapshot()
        with patch("api.studio._llm_enabled", return_value=True), \
                patch("services.studio_generation.media_capabilities", return_value=dict(images=0, videos=0)), \
                patch("services.studio_runtime.StudioRuntime.claim", side_effect=AssertionError("no reservation")):
            estimate = self.post("/preview", plan)
            self.assertTrue(estimate["errors"])
            self.assertFalse(estimate["confirmation"])
            self.assertTrue(estimate["trial_available"])
            self.post("/run", plan, 422)
            with patch("harness.studio.sign_preview", side_effect=AssertionError("no signing")):
                report = self.post("/trial-plan", estimate["plan"])
        self.assertTrue(report["passed"])
        self.assertEqual(report["run_errors"], estimate["errors"])
        self.assertTrue(report["steps"][-1]["output"][0]["video_url"].startswith("mock://"))
        self.assertEqual(self.snapshot(), initial)

    def test_incomplete_branches_do_not_prevent_trials_of_independent_steps(self):
        self.post("/run", dict(revision=0, settings=self.initial["settings"], nodes=list(DEPS)[:5]))
        state = self.wait_for_run()
        before = self.snapshot()
        plan = dict(revision=state["revision"], settings=state["settings"], nodes=list(DEPS)[8:13])
        estimate = self.post("/preview", plan)
        self.assertTrue(estimate["trial_available"])
        self.post("/run", plan, 422)
        report = self.post("/trial-plan", plan)
        self.assertFalse(report["passed"])
        self.assertEqual(report["run_errors"], estimate["errors"])
        self.assertEqual([r["status"] for r in report["steps"]],
                         ["blocked", "success", "success", "blocked", "blocked"])
        self.assertIn("视频片段", report["steps"][0]["detail"])
        self.assertEqual(report["steps"][2]["output"][-1]["end"], 15)
        self.assertEqual(self.snapshot(), before)

    def test_project_bans_and_missing_prerequisites_still_prevent_trials(self):
        project = self.post("/chat", dict(revision=0, message="记住：本项目禁止生成视频"))["project"]
        plan = dict(revision=project["revision"], settings=project["settings"], nodes=list(DEPS))
        before = self.snapshot()
        estimate = self.post("/preview", plan)
        self.assertIn("项目记忆", str(estimate["errors"]))
        self.assertFalse(estimate["trial_available"])
        self.post("/trial-plan", plan, 422)
        missing = dict(plan, nodes=["subtitles"])
        self.assertFalse(self.post("/preview", missing)["trial_available"])
        self.post("/trial-plan", missing, 422)
        self.assertEqual(self.snapshot(), before)

    def test_supplying_prerequisites_in_memory_respects_the_actual_shot_and_audio_branch(self):
        before = self.snapshot()
        plan = dict(revision=0, settings=self.initial["settings"], nodes=["subtitles"], scene_indexes=[2])
        quote = self.post("/preview", plan)
        self.assertFalse(quote["trial_available"])
        self.assertTrue(quote["trial_can_fill"])
        self.post("/trial-plan", plan, 422)
        self.post("/run", plan, 422)
        request = "补齐上游，离线试跑第 2 镜的第 11 步"
        for result in (self.post("/trial-plan?fill_inputs=true", plan),
                       self.post("/chat", dict(revision=0, message=request, use_llm=True))["plan_trial"]):
            self.assertTrue(result["passed"])
            self.assertEqual(result["run_errors"], quote["errors"])
            self.assertEqual(list(result["added"]), [*list(DEPS)[:5], "voiceover"])
            self.assertEqual(result["added"]["storyboard"], [1, 2, 3])
            self.assertEqual(result["added"]["voiceover"], [2])
            self.assertEqual([r["node"] for r in result["steps"]], [*result["added"], "subtitles"])
            self.assertEqual(result["steps"][-1]["scope"], [2])
            self.assertEqual(result["steps"][-1]["output"][0]["start"], 5)
        self.assertEqual(self.snapshot(), before)

    def test_filling_stops_before_breakpoint_does_not_replace_valid_sibling_or_skip_requested_step(self):
        first = dict(revision=0, settings=self.initial["settings"], nodes=[*list(DEPS)[:5], "voiceover"])
        self.post("/run", first)
        done = self.wait_for_run()
        before = self.snapshot()
        plan = dict(revision=done["revision"], settings=done["settings"], scene_indexes=[2],
                    nodes=["quality_check", "voiceover", "subtitles"], pause_after="voiceover")
        trial = self.post("/trial-plan?fill_inputs=true", plan)
        self.assertTrue(trial["passed"])
        self.assertEqual(trial["after_pause"], {"subtitles":[2]})
        self.assertEqual(trial["added"], {"asset_binding":[1, 2, 3], "generate_ref_images":[2], "video_generation":[2]})
        self.assertEqual([r["node"] for r in trial["steps"]], list(DEPS)[5:10])
        self.assertNotEqual(trial["steps"][-1]["output"][0]["version_id"], done["outputs"]["voiceover"][1]["version_id"])
        self.assertEqual(self.snapshot(), before)

    def test_fill_does_not_allow_new_media_steps_outside_the_plan_limits_or_shot_scope(self):
        plan = dict(revision=0, settings=self.initial["settings"], nodes=["quality_check"], scene_indexes=[2],
                    goal=dict(forbidden=["video_generation"]))
        before = self.snapshot()
        self.post("/trial-plan?fill_inputs=true", plan, 422)
        self.post("/trial-plan?fill_inputs=true", dict(plan, goal=None, nodes=["timeline"]), 422)
        self.assertEqual(self.snapshot(), before)
        state = self.post("/chat", dict(revision=0, message="记住：第 2 镜禁止生图"))["project"]
        before = self.snapshot()
        plan.update(revision=state["revision"], goal=None)
        error = self.post("/trial-plan?fill_inputs=true", plan, 422)
        self.assertIn("项目记忆", error["detail"])
        self.assertEqual(self.snapshot(), before)

    def test_fill_stops_at_supplied_footage_even_when_generation_is_forbidden(self):
        from test_studio_continuation import LocalRetryTests
        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        for i in (1,2,3):
            state = LocalRetryTests.add_original(self, state, i)
        plan = dict(revision=state["revision"], settings=state["settings"], nodes=["timeline"],
                    goal=dict(forbidden=["video_generation"]))
        before = self.snapshot()
        report = self.post("/trial-plan?fill_inputs=true", plan)
        self.assertTrue(report["passed"])
        self.assertEqual(list(report["added"]), ["quality_check", "voiceover", "subtitles"])
        self.assertEqual([t["clip"] for t in report["steps"][-1]["output"]],
                         [r["video_url"] for r in state["outputs"]["video_generation"]])
        self.assertEqual(self.snapshot(), before)

    def test_obeys_breakpoint_shot_and_branch_filters_without_advancing_parent(self):
        first = self.plan("执行全流程，在第 5 步后暂停")["plan"]
        trial = self.post("/trial-plan", first)
        self.assertEqual([r["node"] for r in trial["steps"]], list(DEPS)[:5])
        self.assertEqual(list(trial["after_pause"]), list(DEPS)[5:])
        self.post("/run", first)
        paused = self.wait_for_run("paused")
        rev = paused["revision"]
        selected = self.post("/resume-preview", dict(revision=rev, scene_indexes=[2], nodes=["voiceover","subtitles"]))
        before = self.snapshot()
        report = self.post("/trial-plan", selected["plan"])
        self.post("/trial-plan?fill_inputs=true", selected["plan"], 422)
        resumed = self.post("/chat", dict(revision=rev, message="离线试跑剩余步骤", use_llm=True))["plan_trial"]
        self.assertEqual([r["node"] for r in resumed["steps"]], list(DEPS)[5:])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(report["held"], selected["held"])
        self.assertEqual([r["node"] for r in report["steps"]], ["voiceover", "subtitles"])
        self.assertEqual(report["steps"][1]["output"][0]["start"], 5)
        self.assertEqual(report["steps"][0]["scope"], [2])
        self.assertNotIn("description", report["steps"][1]["inputs"]["storyboard"][0])
        for message in ("离线试跑第 2 镜的第 10、11 步", "离线试跑选中的步骤"):
            data = dict(revision=rev, message=message, selected_nodes=["voiceover","subtitles"],
                        selected_shots=[2], use_llm=True)
            out = self.post("/chat", data)["plan_trial"]
            self.assertEqual([(r["node"], r["scope"]) for r in out["steps"]], [("voiceover",[2]), ("subtitles",[2])])
        self.assertEqual(self.snapshot(), before)
        self.post("/trial-plan", first, 409)
        self.post("/chat", dict(revision=rev, message="离线试跑选中的步骤"), 422)
        self.post("/chat", dict(revision=rev, message="离线试跑第 15 步"), 422)

    def test_failed_branch_never_uses_old_results_and_sound_still_runs(self):
        plan = dict(revision=0, settings=self.initial["settings"], nodes=list(DEPS))
        self.post("/run", plan)
        done = self.wait_for_run()
        before = self.snapshot()
        plan.update(revision=done["revision"], nodes=list(DEPS)[5:])

        def broken(_):
            raise ValueError("第 2 镜缺少所需素材")

        with patch.dict(TOOLS, asset_binding=broken):
            report = self.post("/trial-plan", plan)
        self.assertFalse(report["passed"])
        by = {r["node"]: r for r in report["steps"]}
        self.assertIn("缺少所需素材", by["asset_binding"]["detail"])
        self.assertEqual(by["asset_binding"]["status"], "failed")
        for key in ("generate_ref_images", "video_generation", "quality_check", "timeline", "video_integration", "asset_management"):
            self.assertEqual(by[key]["status"], "blocked")
        self.assertEqual(by["voiceover"]["status"], "success")
        self.assertEqual(by["subtitles"]["status"], "success")
        self.assertEqual(self.snapshot(), before)

    def test_an_explicit_delivery_waits_at_review_gates_and_is_never_exported(self):
        plan = self.plan("禁止生成图片和视频，先人工审片，再自动导出 MP4")
        before = self.snapshot()
        trial = self.post("/trial-plan", plan["plan"])
        self.assertEqual(trial["blockers"], plan["goal"]["blockers"])
        self.assertEqual([row["node"] for row in trial["steps"]], list(plan["scopes"]))
        self.assertNotIn("video_integration", plan["scopes"])
        self.assertEqual(self.snapshot(), before)
        self.post("/trial-plan", dict(revision=0, settings=self.initial["settings"], nodes=["subtitles"]), 422)
