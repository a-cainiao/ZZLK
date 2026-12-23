"""Recover a failed batch through the same previews used by chat and the canvas."""
from __future__ import annotations

import unittest
import wave
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import test_studio_integration as fixtures


class LocalRetryTests(unittest.TestCase):
    setUp = fixtures.StudioIntegrationTests.setUp
    post = fixtures.StudioIntegrationTests.post
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run
    plan = fixtures.StudioIntegrationTests.plan

    def test_copy_handoff_preserves_quotes_and_refreshes_only_the_edited_subtitles(self):
        self.post("/run", self.plan("禁止生成图和视频，先看剪辑清单")["plan"])
        state = self.wait_for_run()
        message = "第 1 镜字幕改为“第二镜，先不要走。”，第 3 镜字幕改成「继续到第 7 步」，先看剪辑清单"
        edit = self.post("/chat", dict(revision=state["revision"], message=message, autonomous=True,
                                      goal_limits={"videos": 0, "images": 0}))
        self.assertEqual(edit["plan"]["nodes"], [])
        self.assertEqual(edit["plan"]["scene_indexes"], [1, 3])
        self.assertEqual([c["value"] for c in edit["plan"]["changes"]], ["第二镜，先不要走。", "继续到第 7 步"])
        self.assertEqual(edit["delivery"]["deliverable"], "manifest")
        self.assertEqual(self.client.get(self.path).json()["revision"], state["revision"])
        saved = self.post("/run", edit["plan"])
        self.assertEqual(saved["valid"]["subtitles"], [2])
        self.assertEqual(saved["outputs"]["voiceover"], state["outputs"]["voiceover"])
        request = dict(revision=saved["revision"], delivery=edit["delivery"])
        self.post("/delivery-preview", dict(request, revision=state["revision"]), status=409)
        review = self.post("/delivery-preview", request)
        self.assertEqual(review["scopes"], dict(subtitles=[1, 3], timeline=[0], video_integration=[0]))
        self.assertFalse(review["errors"] or review["real_media"])
        self.assertEqual(review["plan"]["goal_limits"]["videos"], 0)
        self.post("/run", review["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["outputs"]["timeline"][2]["text"], "继续到第 7 步")
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_voice_edit_and_delivery_return_to_the_original_review_gate(self):
        self.enterContext(patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture))
        self.post("/run", self.plan("禁止生成视频，旁白先试听定版，先人工审片，再导出720p MP4")["plan"])
        state = self.wait_for_run("paused")
        message = "把第 2 镜的旁白换成“还有一站。”，旁白先试听定版，再导出 MP4"
        draft = self.post("/chat", {"revision": state["revision"], "message": message})
        self.assertEqual(draft["return_to"], "本地 MP4")
        self.assertEqual(draft["delivery"]["audio"], "narration")
        self.assertTrue(draft["delivery"]["require_voice_review"])
        saved = self.post("/run", draft["plan"])
        review = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertEqual(review["plan"]["resume_id"], state["run"]["id"])
        self.assertTrue(review["goal"]["require_review"])
        self.assertEqual(review["plan"]["export_resolution"], "720p")
        self.assertEqual(review["scopes"], dict(voiceover=[2], subtitles=[2]))
        self.assertFalse(review["errors"] or review["real_media"])
        self.post("/run", review["plan"])
        done = self.wait_for_run("paused")
        self.assertEqual(done["director_task"]["id"], state["director_task"]["id"])
        self.assertEqual(done["outputs"]["voiceover"][1]["text"], "还有一站。")
        self.assertEqual(done["outputs"]["voiceover"][2], state["outputs"]["voiceover"][2])
        self.assertNotIn("video_generation", done["outputs"])
        self.assertNotIn("video_integration", done["outputs"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_copy_handoff_rejects_conflicts_or_an_ambiguous_batch_before_mutation(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        for message in ("第2镜字幕改成“好”，第2镜字幕改成“再见”，先看剪辑清单",
                        "第2镜字幕改成“好”，第5镜字幕改成“再见”，先看剪辑清单",
                        "第2镜字幕改成“好”，再导出MP4，先看剪辑清单",
                        "第2镜字幕改成“好”，第3镜画面改成“夜晚”，再导出MP4"):
            with self.subTest(message=message):
                self.post("/chat", dict(revision=state["revision"], message=message), status=422)
        self.assertEqual(self.client.get(self.path).json()["revision"], state["revision"])

    def test_chat_advances_one_step_at_a_time_without_losing_the_parent(self):
        self.post("/run", self.plan("运行到第 11 步，在第 4 步后暂停")["plan"])
        state = self.wait_for_run("paused")
        task = state["director_task"]
        self.assertEqual(state["run"]["pending"], ["storyboard", "voiceover", "subtitles"])
        for message, key, after in (
                ("继续，只跑下一步", "storyboard", ["voiceover", "subtitles"]),
                ("继续未完成的执行，在第 10 步后暂停", "voiceover", ["subtitles"]),
                ("继续到第 11 步", "subtitles", [])):
            before = state
            preview = self.plan(message, state["revision"])
            self.assertEqual(preview["plan"]["resume_id"], state["run"]["id"])
            self.assertEqual(list(preview["scopes"]), [key])
            self.assertEqual(list(preview["after_pause"]), after)
            self.post("/run", preview["plan"])
            state = self.wait_for_run("paused" if after else "success")
            self.assertEqual(state["director_task"]["id"], task["id"])
            self.assertEqual(state["director_task"]["authorized"], task["authorized"])
            self.assertEqual(state["run"]["pending"], after)
            self.assertEqual(len(state["logs"]), len(before["logs"]) + 1)
            self.assertEqual(state["logs"][-1]["node"], key)
        self.assertEqual(state["director_task"]["status"], "completed")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_shot_batches_stop_before_project_delivery_and_rejoin_the_same_goal(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        initial = self.wait_for_run("paused")
        task = initial["director_task"]
        first = self.plan("只继续第 2 镜，到第 7 步暂停", initial["revision"])
        self.assertEqual(first["plan"]["resume_id"], initial["run"]["id"])
        self.assertEqual(first["plan"]["resume_scenes"], [2])
        self.assertEqual(first["plan"]["scene_indexes"], [])
        self.assertEqual(first["scopes"], dict(asset_binding=[2], generate_ref_images=[2]))
        self.assertEqual(first["after_pause"], {k: [2] for k in self.nodes[7:11]})
        self.assertEqual(first["held"], {k: [1, 3] if k in self.nodes[5:11] else [0] for k in self.nodes[5:]})
        self.assertEqual(first["videos"], 0)
        self.assertEqual(set(first["frame_plan"]), {"2"})
        self.post("/run", first["plan"])
        state = self.wait_for_run("paused")
        self.assertEqual(state["valid"]["asset_binding"], [2])
        self.assertEqual(state["run"]["remaining"]["generate_ref_images"], [1, 3])
        self.assertEqual(state["run"]["remaining"]["video_generation"], [1, 2, 3])
        self.assertEqual(state["director_task"]["id"], task["id"])
        self.assertEqual(state["director_task"]["authorized"], task["authorized"])
        second = self.post("/chat", dict(revision=state["revision"], message="继续选中的镜头", selected_shots=[2]))
        self.assertEqual(second["scopes"], {k: [2] for k in self.nodes[7:11]})
        self.assertFalse(second["images"])
        self.post("/run", second["plan"])
        state = self.wait_for_run("paused")
        self.assertEqual(state["outputs"]["subtitles"][0]["start"], 5)
        self.assertNotIn("timeline", state["outputs"])
        self.assertTrue(all(r["scope"] == [2] for r in state["logs"][5:]))
        self.post("/chat", dict(revision=state["revision"], message="继续第 2 镜"), status=422)
        next_batch = self.plan("继续第 1、3 镜", state["revision"])
        self.assertEqual(next_batch["scopes"], {k: [1, 3] for k in self.nodes[5:11]})
        self.assertEqual(next_batch["held"], {k: [0] for k in self.nodes[11:]})
        self.post("/run", next_batch["plan"])
        ready = self.wait_for_run("paused")
        self.assertEqual(ready["run"]["pending"], self.nodes[11:])
        self.assertEqual(ready["outputs"]["video_generation"][1], state["outputs"]["video_generation"][0])
        rest = self.plan("继续", ready["revision"])
        self.assertFalse(rest["plan"]["resume_scenes"])
        self.assertEqual(rest["scopes"], next_batch["held"])
        self.post("/run", rest["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], task["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["timeline"][-1]["end"], 15)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_resume_selected_steps_and_shots_then_rejoin_picture_without_repeating_audio(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        start = self.wait_for_run("paused")
        task = start["director_task"]
        audio = self.plan("只继续第 2 镜的第 10、11 步", start["revision"])
        self.assertEqual(audio["plan"]["resume_scenes"], [2])
        self.assertEqual(audio["plan"]["resume_nodes"], ["voiceover", "subtitles"])
        self.assertEqual(audio["scopes"], {"voiceover": [2], "subtitles": [2]})
        self.assertEqual(audio["held"]["voiceover"], [1, 3])
        self.assertEqual(audio["held"]["generate_ref_images"], [1, 2, 3])
        self.assertEqual(audio["held"]["video_generation"], [1, 2, 3])
        self.assertFalse(audio["images"] or audio["videos"] or audio["real_media"])
        self.post("/run", audio["plan"])
        state = self.wait_for_run("paused")
        self.assertEqual(state["director_task"]["id"], task["id"])
        self.assertEqual(state["director_task"]["authorized"], task["authorized"])
        self.assertEqual(state["valid"]["voiceover"], [2])
        self.assertNotIn("asset_binding", state["outputs"])
        remaining = self.plan("继续第 10–11 步", state["revision"])
        self.assertEqual(remaining["scopes"], {"voiceover": [1, 3], "subtitles": [1, 3]})
        self.post("/run", remaining["plan"])
        state = self.wait_for_run("paused")
        self.assertEqual(state["run"]["pending"], self.nodes[5:9] + self.nodes[11:])
        selection = dict(revision=state["revision"], message="继续选中的镜头和步骤",
                         selected_nodes=["asset_binding", "generate_ref_images"], selected_shots=[1, 3])
        binding = self.post("/chat", selection)
        self.assertEqual(binding["scopes"], {"asset_binding": [1, 3], "generate_ref_images": [1, 3]})
        self.post("/run", binding["plan"])
        ready = self.wait_for_run("paused")
        rest = self.plan("继续", ready["revision"])
        self.assertIsNone(rest["plan"]["resume_nodes"])
        self.assertIsNone(rest["plan"]["resume_scenes"])
        self.assertEqual(rest["scopes"]["generate_ref_images"], [2])
        self.assertEqual(rest["scopes"]["video_generation"], [1, 2, 3])
        self.assertNotIn("voiceover", rest["scopes"])
        self.post("/run", rest["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], task["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["subtitles"], state["outputs"]["subtitles"])
        attempts = done["director_task"]["attempts"]
        self.assertEqual(attempts[0]["pause_after"], "storyboard")
        self.assertEqual(attempts[0]["after_pause"]["timeline"], [0])
        self.assertEqual(attempts[1]["held"], audio["held"])
        self.assertEqual(attempts[1]["scopes"], audio["scopes"])
        for query in ("查看第二轮执行记录", "第 2 轮做了什么？"):
            answer = self.post("/chat", dict(revision=done["revision"], message=query, use_llm=True))
            self.assertEqual(answer, dict(task_round=dict(number=2, revision=done["revision"], task_id=task["id"])))
        self.post("/chat", dict(revision=done["revision"], message="查看第 6 轮计划"), status=422)
        self.assertEqual(self.client.get(self.path).json()["revision"], done["revision"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_resume_node_guard_and_paid_work_not_in_audio_batch(self):
        raw = dict(revision=0, settings=self.initial["settings"], nodes=self.nodes[:11], goal={},
                   real_images=True, real_video=True, pause_after="storyboard", goal_limits={"images":0,"videos":0})
        self.post("/run", raw)
        state = self.wait_for_run("paused")
        original = dict(revision=state["revision"], scene_indexes=[2])
        for nodes in ([], ["storyboard"], ["brief"], ["timeline"], ["voiceover","voiceover"], ["unknown"],
                      ["generate_ref_images"], ["subtitles"], ["quality_check", "voiceover"]):
            with self.subTest(nodes=nodes):
                self.post("/resume-preview", dict(original, nodes=nodes), status=422)
        self.post("/chat", dict(revision=state["revision"], message="继续选中步骤"), status=422)
        preview = self.post("/resume-preview", dict(original, nodes=["voiceover","subtitles"], through="next"))
        self.assertFalse(preview["errors"])
        self.assertEqual(preview["scopes"], {"voiceover":[2]})
        self.assertEqual(preview["after_pause"], {"subtitles":[2]})
        self.assertFalse(preview["real_media"] or preview["confirmation"])
        self.post("/run", dict(preview["plan"], pause_after="video_generation"), status=422)
        self.post("/run", preview["plan"])
        paused = self.wait_for_run("paused")
        rest = self.post("/resume-preview", dict(revision=paused["revision"]))
        self.assertEqual(rest["scopes"]["voiceover"], [1,3])
        self.assertEqual(rest["scopes"]["subtitles"], [1,2,3])
        self.assertTrue(rest["errors"])
        self.assertFalse(rest["confirmation"])
        self.assertEqual(rest["plan"]["goal_limits"]["videos"], 0)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_scoped_resume_manual_checkpoint_and_guard_invalid_selections(self):
        plan = dict(revision=0, settings=self.initial["settings"], nodes=self.nodes[:7],
                    scene_indexes=[1, 3], pause_after="key_elements")
        self.post("/run", plan)
        state = self.wait_for_run("paused")
        self.post("/resume-preview", dict(revision=state["revision"], scene_indexes=[1]), status=422)
        first = self.post("/resume-preview", dict(revision=state["revision"], through="next"))
        self.post("/run", first["plan"])
        state = self.wait_for_run("paused")
        self.post("/chat", dict(revision=state["revision"], message="继续选中的镜头"), status=422)
        for ids in ([], [2], [1, 2], [4], [True], [1, 1], [0]):
            with self.subTest(ids=ids):
                self.post("/resume-preview", dict(revision=state["revision"], scene_indexes=ids), status=422)
        self.post("/preview", dict(plan, revision=state["revision"], resume_scenes=[1]), status=422)
        scoped = self.post("/resume-preview", dict(revision=state["revision"], scene_indexes=[3], through="next"))
        self.assertEqual(scoped["scopes"], {"asset_binding": [3]})
        self.assertEqual(scoped["after_pause"], {"generate_ref_images": [3]})
        self.post("/run", scoped["plan"])
        paused = self.wait_for_run("paused")
        self.assertFalse(paused.get("director_task"))
        self.assertEqual(paused["run"]["remaining"]["generate_ref_images"], [1, 3])
        self.assertEqual(paused["run"]["remaining"]["asset_binding"], [1, 2])
        self.post("/run", self.plan("继续", paused["revision"])["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["valid"]["asset_binding"], [1, 2, 3])
        self.assertEqual(done["valid"]["generate_ref_images"], [1, 3])

    def test_shot_resume_quotes_only_requested_images_keeps_caps_and_confirmations(self):
        raw = dict(revision=0, settings=dict(self.initial["settings"], frame_mode="first_frame_only"),
                   nodes=self.nodes[:7], pause_after="asset_binding", real_images=True, goal={},
                   goal_limits={"images": 1, "videos": 0})
        self.post("/run", raw)
        state = self.wait_for_run("paused")
        with patch("services.studio_generation.media_capabilities", return_value=dict(images=2, videos=0)):
            full = self.post("/resume-preview", dict(revision=state["revision"]))
            self.assertTrue(full["errors"])
            selected = self.post("/resume-preview", dict(revision=state["revision"], scene_indexes=[2]))
            self.assertEqual(selected["images"], 1)
            self.assertEqual(selected["errors"], [])
            self.assertTrue(selected["confirmation"])
            self.assertEqual(selected["held"], {"generate_ref_images": [1, 3]})
            self.assertEqual(selected["plan"]["goal_limits"]["images"], 1)
            self.post("/run", selected["plan"], status=422)
            other = self.client.post(self.path + "/run", json=dict(selected["plan"], resume_scenes=[3]),
                                     headers={"X-Studio-Confirm": selected["confirmation"]})
            self.assertEqual(other.status_code, 422)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.assertEqual(self.client.get(self.path).json()["revision"], state["revision"])

    def test_shot_resume_lease_loss_restores_held_work_but_never_replays_the_finished_shot(self):
        from api import studio
        self.post("/run", self.plan("运行到第11步，第5步后暂停")["plan"])
        original = self.wait_for_run("paused")
        preview = self.plan("继续第2镜", original["revision"])
        self.post("/run", dict(preview["plan"], instruction="替换原计划"), status=422)
        self.post("/run", preview["plan"])
        done = self.wait_for_run("paused")
        self.assertEqual(done["valid"]["subtitles"], [2])
        store = studio.studio.store
        checkpoint = store.get(done["id"], done["logs"][-1]["revision"])
        self.assertEqual(checkpoint["run"]["status"], "running")
        self.assertEqual(checkpoint["run"]["pending"], [])
        self.assertEqual(checkpoint["run"]["held"], dict(voiceover=[1, 3], subtitles=[1, 3]))
        checkpoint["revision"] = done["revision"]
        store.save(checkpoint, "模拟进程在归还剩余镜头前中断")
        restored = self.client.get(self.path).json()
        self.assertEqual(restored["run"]["status"], "paused")
        self.assertEqual(restored["run"]["remaining"], dict(voiceover=[1, 3], subtitles=[1, 3]))
        self.assertEqual(restored["director_task"]["id"], original["director_task"]["id"])
        self.post("/resume", dict(revision=restored["revision"]))
        complete = self.wait_for_run()
        self.assertEqual(complete["director_task"]["status"], "completed")
        self.assertEqual([row["scope"] for row in complete["logs"] if row["node"] == "subtitles"], [[2], [1, 3]])

    def test_shot_batch_obeys_new_scoped_memory_and_keeps_skipped_work(self):
        self.post("/run", self.plan("运行到第7步，在第6步后暂停")["plan"])
        initial = self.wait_for_run("paused")
        blocked = self.post("/chat", dict(revision=initial["revision"], message="记住：第2镜禁止生成图片"))["project"]
        denied = self.post("/chat", dict(revision=blocked["revision"], message="继续第2镜"))
        self.assertIn("项目记忆", str(denied["errors"]))
        self.post("/run", denied["plan"], status=422)
        allowed = self.plan("只继续第一、三镜", blocked["revision"])
        self.assertEqual(allowed["scopes"], {"generate_ref_images": [1, 3]})
        self.post("/run", allowed["plan"])
        state = self.wait_for_run("paused")
        self.assertEqual(state["valid"]["generate_ref_images"], [1, 3])
        self.assertEqual(state["run"]["remaining"]["generate_ref_images"], [2])
        self.assertEqual(state["director_task"]["id"], initial["director_task"]["id"])
        self.assertTrue(self.post("/resume-preview", dict(revision=state["revision"]))["errors"])

    def test_breakpoint_does_not_preapprove_or_reserve_later_media(self):
        plan = dict(revision=0, settings=dict(self.initial["settings"], frame_mode="first_frame_only"),
                    nodes=self.nodes[:8], pause_after="storyboard", real_images=True, real_video=True,
                    scene_indexes=[2], goal={}, goal_limits={"images": 0, "videos": 0})
        preview = self.post("/preview", plan)
        self.assertEqual(preview["errors"], [])
        self.assertEqual(list(preview["scopes"]), self.nodes[:5])
        self.assertEqual(list(preview["after_pause"]), self.nodes[5:8])
        self.assertEqual((preview["images"], preview["videos"]), (0, 0))
        self.assertFalse(preview["real_media"])
        self.assertFalse(preview["confirmation"])
        self.post("/run", preview["plan"])
        paused = self.wait_for_run("paused")
        self.assertEqual(paused["run"]["pending"], self.nodes[5:8])
        self.assertEqual(paused["director_task"]["authorized"]["generate_ref_images"], [2])
        for text in ("继续到第 4 步", "继续到第 12 步", "继续到第 16 步"):
            self.post("/chat", {"revision": paused["revision"], "message": text}, status=422)
        one = self.plan("下一步", paused["revision"])
        self.assertEqual(one["scopes"], {"asset_binding": [1, 2, 3]})
        self.assertEqual(one["after_pause"], {"generate_ref_images": [2], "video_generation": [2]})
        self.post("/run", one["plan"])
        ready = self.wait_for_run("paused")
        self.assertEqual(ready["director_task"]["id"], paused["director_task"]["id"])
        pending = self.post("/resume-preview", {"revision": ready["revision"], "through": "next"})
        self.assertEqual(pending["scopes"], {"generate_ref_images": [2]})
        self.assertEqual((pending["images"], pending["videos"]), (1, 0))
        self.assertTrue(pending["errors"])
        self.assertFalse(pending["confirmation"])
        self.post("/run", pending["plan"], status=422)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.assertNotIn("generate_ref_images", ready["outputs"])

    def add_original(self, state, index):
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/{index}?revision={state['revision']}",
                                        files={"file": ("original.mp4", f"LOCAL-{index}".encode())})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_paid_frame_preview_skips_shots_with_an_adopted_original(self):
        """Enabling real frames for a full run must not invalidate a reusable clip."""
        self.post("/run", self.plan("先做分镜")["plan"])
        board = self.wait_for_run()
        state = self.add_original(board, 2)
        caps = {"images": 2, "videos": 0}
        with patch("services.studio_generation.media_capabilities", return_value=caps):
            for locked in (False, True):
                if locked:
                    state = self.post("/lock", dict(revision=state["revision"], scene_index=2,
                                                    node="video_generation", locked=True))
                plan = self.plan("自动完成整片", state["revision"])["plan"]
                plan["settings"]["frame_mode"] = "first_frame_only"
                preview = self.post("/preview", dict(plan, real_images=True, goal_limits={"images": 2, "videos": 0}))
                self.assertFalse(preview["errors"])
                for step in ("asset_binding", "generate_ref_images", "video_generation"):
                    self.assertEqual(preview["scopes"][step], [1, 3])
                self.assertEqual(preview["reused"]["video_generation"], [2])
                self.assertEqual(preview["images"], 2)
                self.assertNotIn("2", preview["frame_plan"])
                self.assertNotIn("video_generation", preview["invalidated"])
                self.assertNotIn("video_generation", preview["replaced"])
                if not locked:
                    # A direct request for 07 remains a real edit, with explicit impact.
                    only_frames = self.post("/preview", dict(plan, nodes=["asset_binding", "generate_ref_images"],
                                                            scene_indexes=[2], goal={}, real_images=True))
                    self.assertEqual(only_frames["scopes"]["generate_ref_images"], [2])
                    self.assertEqual(only_frames["invalidated"]["video_generation"], [2])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.assertEqual(self.client.get(self.path).json()["revision"], state["revision"])

    def test_timeline_frame_strategy_edit_reopens_only_the_missing_tail_at_a_checkpoint(self):
        plan = self.plan("执行全流程，在第 7 步后暂停")["plan"]
        plan["settings"].update(frame_mode="first_frame_only", frame_overrides={})
        self.post("/run", plan)
        paused = self.wait_for_run("paused")
        originally = paused["outputs"]["generate_ref_images"]
        shots = deepcopy(paused["outputs"]["storyboard"])
        shots[1]["caption"] = "午后相遇"
        edited = self.post("/edit/storyboard", dict(revision=paused["revision"], value=shots,
                                                    frame_mode="first_frame_only", frame_overrides={"2":"first_last_frame"}))
        self.assertEqual(edited["run"]["pending"][0], "generate_ref_images")
        self.assertEqual(edited["run"]["remaining"]["generate_ref_images"], [2])
        self.assertEqual(edited["retained_first"], [2])
        resumed = self.plan("继续", edited["revision"])
        self.assertEqual(resumed["images"], 1)
        self.assertEqual(resumed["frame_plan"]["2"]["reuse_first_url"], originally[1]["first_frame_url"])
        self.post("/run", resumed["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], paused["director_task"]["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["subtitles"][1]["text"], "午后相遇")
        self.assertEqual(done["outputs"]["generate_ref_images"][::2], originally[::2])
        self.assertTrue(done["outputs"]["generate_ref_images"][1]["last_frame_url"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_import_during_breakpoint_satisfies_upstream_work_without_faking_results(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        paused = self.wait_for_run("paused")
        imported = self.add_original(paused, 2)
        resume = self.plan("继续未完成的执行", imported["revision"])
        for key in ("asset_binding", "generate_ref_images", "video_generation"):
            self.assertEqual(resume["scopes"][key], [1, 3])
        with patch("tools.production.check_clip", side_effect=fixtures.checked_fixture):
            self.post("/run", resume["plan"])
            done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["director_task"]["id"], paused["director_task"]["id"])
        self.assertEqual(done["director_task"]["authorized"], paused["director_task"]["authorized"])
        for key in ("asset_binding", "generate_ref_images"):
            self.assertEqual(done["valid"][key], [1, 3])
        self.assertEqual(done["outputs"]["video_generation"][1], imported["outputs"]["video_generation"][0])
        self.assertTrue(all(r["passed"] for r in done["director_task"]["checks"]))
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_import_all_during_breakpoint_never_regenerates_preparation(self):
        self.post("/run", self.plan("执行全流程，在第 5 步后暂停")["plan"])
        state = self.wait_for_run("paused")
        for i in range(1, 4):
            state = self.add_original(state, i)
        remaining = self.plan("继续", state["revision"])
        self.assertEqual((remaining["images"], remaining["videos"]), (0, 0))
        self.assertEqual(list(remaining["scopes"]), self.nodes[8:])
        with patch("tools.production.check_clip", side_effect=fixtures.checked_fixture):
            self.post("/run", remaining["plan"])
            done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["video_generation"], state["outputs"]["video_generation"])
        self.assertNotIn("generate_ref_images", done["outputs"])
        self.assertNotIn("asset_binding", done["outputs"])

    def test_import_frame_after_breakpoint_survives_local_debug_and_reload(self):
        self.post("/run", self.plan("运行到第 7 步，在第 5 步后暂停")["plan"])
        paused = self.wait_for_run("paused")
        key = fixtures.StudioIntegrationTests.upload_test_image(self)
        state = self.post("/frames", dict(revision=paused["revision"], scene_index=2, first=key))
        self.post("/run", self.plan("第 1 镜只调试第 6 步", state["revision"])["plan"])
        state = self.wait_for_run("paused")
        remaining = self.plan("继续", state["revision"])
        self.assertEqual(remaining["supplied"], {"generate_ref_images": [2]})
        self.assertEqual(remaining["scopes"], {"asset_binding": [3], "generate_ref_images": [1, 3]})
        self.post("/run", remaining["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["generate_ref_images"][1]["first_frame_url"], "studio-reference://" + key)
        self.assertEqual(done["valid"]["asset_binding"], [1, 3])

    def test_supplied_clip_completes_a_scoped_frame_gate_without_reopening_it(self):
        self.post("/run", dict(revision=0, settings=self.initial["settings"], nodes=self.nodes[:8],
                               scene_indexes=[2], goal={"require_frame_review": True}, reuse_valid=True))
        paused = self.wait_for_run("paused")
        self.assertEqual(paused["run"]["pending"], ["video_generation"])
        done = self.add_original(paused, 2)
        self.assertEqual(done["run"]["pending"], [])
        self.assertEqual(done["run"]["status"], "success")
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["director_task"]["blockers"], [])
        self.assertFalse(done["director_task"]["deferred"])

    def test_manual_input_can_complete_a_single_shot_plan_before_first_binding(self):
        self.post("/run", dict(revision=0, settings=self.initial["settings"], nodes=self.nodes[:8],
                               scene_indexes=[2], goal={}, reuse_valid=True, pause_after="storyboard"))
        paused = self.wait_for_run("paused")
        self.assertEqual(paused["run"]["remaining"]["asset_binding"], [1, 2, 3])
        done = self.add_original(paused, 2)
        self.assertEqual(done["run"]["pending"], [])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertNotIn("generate_ref_images", done["outputs"])
        self.assertNotIn("asset_binding", done["outputs"])

    def fail_second_voice(self, *, manual=False):
        from services.project_media import voice_tracks

        self.enterContext(patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture))
        observed = []

        def speech(root, project, rows):
            observed.append(rows[0]["scene_index"])
            if observed == [1, 2]:
                raise ValueError("测试语音包不可用")
            voice_tracks(root, project, rows)

        self.enterContext(patch("tools.production.voice_tracks", side_effect=speech))
        plan = self.plan("为全部镜头离线配音")["plan"]
        if manual:
            plan["goal"] = None
        self.post("/run", dict(plan, goal_limits={"videos": 0, "images": 0}))
        failed = self.wait_for_run("failed")
        self.assertEqual(observed, [1, 2])
        self.assertEqual(failed["run"]["remaining"]["voiceover"], [2, 3])
        return failed, observed

    def test_chat_retry_only_failed_shot_then_continue_original_audition(self):
        failed, observed = self.fail_second_voice()
        task = failed["director_task"]
        retry = self.plan("只重试失败的镜头", failed["revision"])
        self.assertEqual(retry.get("return_to"), task["label"])
        self.assertEqual(retry["scopes"], {"voiceover": [2]})
        self.assertTrue(retry["plan"]["local_speech"])
        self.assertFalse(retry["plan"]["use_llm"])
        self.assertEqual(retry["retry_revision"], failed["logs"][-1]["revision"])
        self.assertEqual(self.client.get(self.path).json()["revision"], failed["revision"])
        self.assertEqual(observed, [1, 2])
        self.post("/run", retry["plan"])
        fixed = self.wait_for_run("paused")
        self.assertEqual(fixed["run"]["id"], failed["run"]["id"])
        self.assertEqual(fixed["run"]["active"], [])
        self.assertEqual(fixed["run"]["remaining"]["voiceover"], [3])
        self.assertEqual(fixed["director_task"]["limits"], task["limits"])
        self.assertEqual(fixed["director_task"]["findings"][-1]["resolved"], fixed["revision"])
        self.assertEqual(fixed["retry_targets"], [])
        self.post("/run", self.plan("继续未完成的执行", fixed["revision"])["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], task["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["voiceover"][0], failed["outputs"]["voiceover"][0])
        self.assertEqual(observed, [1, 2, 2, 3])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_lost_audition_during_failure_joins_remaining_work_without_replacing_the_failure(self):
        from api import studio
        from services.project_media import media_path

        failed, observed = self.fail_second_voice()
        first, = failed["outputs"]["voiceover"]
        media_path(studio.studio.store.path.parent, failed["id"], first["audio_url"].split("//")[1]).unlink()
        current = self.client.get(self.path).json()
        self.assertEqual(current["run"]["status"], "failed")
        self.assertIn("测试语音包不可用", current["run"]["detail"])
        self.assertEqual(current["retry_targets"][0]["scope"], [2])
        self.assertEqual(current["run"]["remaining"]["voiceover"], [1, 2, 3])
        retry = self.plan("只重试失败的镜头", current["revision"])
        self.assertEqual(retry["scopes"], {"voiceover": [2]})
        self.post("/run", retry["plan"])
        paused = self.wait_for_run("paused")
        remaining = self.plan("继续未完成的执行", paused["revision"])
        self.assertEqual(remaining["scopes"], {"voiceover": [1, 3]})
        self.post("/run", remaining["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["director_task"]["id"], failed["director_task"]["id"])
        self.assertEqual(observed, [1, 2, 2, 1, 3])
        self.assertFalse(done["review"]["missing_speech"])

    def test_mp4_checkpoint_can_recover_only_the_lost_generated_voice_and_needs_new_approval(self):
        from api import studio
        from services.project_media import media_path

        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture) as synth:
            request = "禁止生成视频，先人工审片，旁白先试听定版，再导出 720p MP4"
            self.post("/run", self.plan(request)["plan"])
            state = self.wait_for_run("paused")
            self.assertEqual(synth.call_count, 3)
            for i in range(1, 4):
                state = self.post("/review", dict(revision=state["revision"], target="voiceover",
                                                 scene_index=i, verdict="approved"))
            task = state["director_task"]
            takes = state["outputs"]["voiceover"]
            path = media_path(studio.studio.store.path.parent, state["id"], takes[1]["audio_url"].split("//")[1])
            path.write_bytes(path.read_bytes()[:-2] + b"xx")
            changed = self.client.get(self.path).json()
            self.assertEqual(changed["review"]["missing_speech"], [2])
            self.assertEqual(changed["review"]["narration_pending"], [2])
            self.assertEqual(changed["run"]["remaining"]["voiceover"], [2])
            self.assertEqual(changed["run"]["remaining"]["subtitles"], [2])
            preview = self.plan("继续第 2 镜", changed["revision"])
            self.assertEqual(preview["scopes"], dict(voiceover=[2], subtitles=[2]))
            self.assertTrue(preview["plan"]["local_speech"])
            self.assertTrue(preview["goal"]["require_voice_review"])
            self.assertTrue(preview["goal"]["require_review"])
            self.assertEqual(preview["plan"]["export_resolution"], "720p")
            self.post("/run", preview["plan"])
            next_state = self.wait_for_run("paused")
        self.assertEqual(synth.call_count, 4)
        self.assertEqual(next_state["director_task"]["id"], task["id"])
        self.assertFalse(next_state["review"]["missing_speech"])
        self.assertEqual(next_state["review"]["narration_pending"], [2])
        for i in ("1", "3"):
            self.assertEqual(next_state["voice_approvals"][i], state["voice_approvals"][i])
        self.assertEqual(next_state["outputs"]["voiceover"][::2], takes[::2])
        new = next_state["outputs"]["voiceover"][1]
        self.assertNotEqual(new["version_id"], takes[1]["version_id"])
        self.assertFalse(new.get("review"))
        rest = self.plan("继续", next_state["revision"])
        self.assertIn("第 2 镜旁白试听定版", str(rest["goal"]["blockers"]))
        approved = self.post("/review", dict(revision=next_state["revision"], target="voiceover",
                                             scene_index=2, verdict="approved"))
        self.assertEqual(approved["voice_approvals"]["2"]["version_id"], new["version_id"])
        self.assertNotIn("voiceover", approved["run"]["pending"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_missing_user_recording_and_locked_audition_are_not_replaced_by_generated_speech(self):
        from api import studio
        from services.project_media import media_path

        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture):
            self.post("/run", self.plan("先试听定版，再自动导出 MP4")["plan"])
            state = self.wait_for_run("paused")
        root = studio.studio.store.path.parent
        original = state["outputs"]["voiceover"]
        wav = media_path(root, state["id"], original[0]["audio_url"].split("//")[1]).read_bytes()
        upload = self.client.post(f"{self.path}/recordings/1?revision={state['revision']}",
                                  files={"file": ("recorded.wav", wav)})
        self.assertEqual(upload.status_code, 200, upload.text)
        state = self.post("/lock", dict(revision=upload.json()["revision"], node="voiceover", scene_index=2, locked=True))
        for row in state["outputs"]["voiceover"]:
            media_path(root, state["id"], row["audio_url"].split("//")[1]).unlink()
        plan = self.plan("继续", state["revision"])
        # The recording import also invalidated the first subtitle, not its audio.
        self.assertEqual(plan["scopes"], dict(voiceover=[3], subtitles=[1, 3]))
        self.assertIn("第 1、2、3 镜旁白试听定版", str(plan["goal"]["blockers"]))
        self.post("/chat", dict(revision=state["revision"], message="继续第 1 镜，到第 10 步"), status=422)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_failed_manual_run_survives_a_text_only_debug_step(self):
        failed, observed = self.fail_second_voice(manual=True)
        debug = self.post("/preview", dict(revision=failed["revision"], nodes=["voiceover"],
                                           scene_indexes=[2], settings=failed["settings"]))
        self.assertEqual(debug.get("return_to"), "画布调试")
        self.post("/run", debug["plan"])
        after = self.wait_for_run("paused")
        self.assertFalse(after.get("director_task"))
        self.assertEqual(after["run"]["remaining"]["voiceover"], [2, 3])
        target, = after["retry_targets"]
        self.assertEqual((target["node"], target["scope"]), ("voiceover", [2]))
        payload = dict(revision=after["revision"], source=target["revision"])
        self.post("/retry-preview", dict(payload, revision=failed["revision"]), status=409)
        self.post("/retry-preview", dict(payload, source=after["logs"][-1]["revision"]), status=422)
        retry = self.post("/retry-preview", payload)
        self.assertEqual(retry["scopes"], {"voiceover": [2]})
        self.post("/run", retry["plan"])
        fixed = self.wait_for_run("paused")
        self.assertEqual(fixed["run"]["remaining"]["voiceover"], [3])
        self.assertEqual(observed, [1, 2, 2])
        self.post("/retry-preview", dict(payload, revision=fixed["revision"]), status=422)

    def test_retry_will_not_replay_a_paid_or_unrelated_failure(self):
        from harness import goals
        original, _ = self.fail_second_voice()
        for key, switch in (("storyboard", "use_llm"), ("generate_ref_images", "real_images"),
                            ("video_generation", "real_video"), ("video_integration", "export_mode")):
            with self.subTest(key=key):
                failed = deepcopy(original)
                prior = failed["logs"][-1]
                run = failed["run"]
                run.update(pending=[key], active=[key], remaining={key: [2]})
                run["plan"].update(nodes=[key], **{switch: "narration" if switch == "export_mode" else True})
                prior.update(node=key)
                failed["director_task"]["boundaries"][switch] = True
                failed["director_task"]["authorized"] = {key: [2]}
                self.assertEqual(goals.retry_targets(failed), [])
        self.post("/retry-preview", dict(revision=original["revision"], source=0), status=422)

    def test_first_audition_honors_the_shortest_cut_before_asking_for_approval(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        shots = state["outputs"]["storyboard"]
        shots[1]["dialogue_or_voiceover"] = "到了。下一班车即将进站。"
        state = self.post("/edit/storyboard", dict(revision=state["revision"], value=shots))
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            uploaded = self.client.post(f"{self.path}/footage/2?revision={state['revision']}",
                                        files={"file": ("second.mp4", b"clip")})
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        state = uploaded.json()
        version = state["outputs"]["video_generation"][0]["version_id"]
        cuts = [dict(scene_index=2, version_id=version, clip_in=0, duration=d) for d in (5, 2)]
        state = self.post("/edit-decision", dict(revision=state["revision"], cuts=cuts))
        plan = self.plan("不重拍，旁白先试听定版再导出 MP4", state["revision"])["plan"]
        self.assertTrue(plan["local_speech"])

        def speak(cues, path):
            length = 1 if cues[0]["text"] == "到了。" else 3
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x01\x00" * (22050 * length) + b"\x00\x00" * (22050 * (5 - length)))

        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.project_media.synthesize_narration", side_effect=speak) as speech, \
                patch("services.project_media.render_local", side_effect=AssertionError("no export before review")):
            self.post("/run", plan)
            failed = self.wait_for_run("failed")
            self.assertIn("第 2 镜配音需 3.00 秒，可用 2 秒", failed["run"]["detail"])
            self.assertFalse(failed["valid"].get("voiceover"))
            self.assertFalse(failed.get("voice_approvals"))
            target, = failed["retry_targets"]
            retry = self.plan("只重试失败的步骤", failed["revision"])
            self.assertEqual(retry["retry_voice"]["available_seconds"], 2)
            self.assertEqual(retry["retry_voice"]["suggestion"], "到了。")
            fixed = self.post("/retry-preview", dict(revision=failed["revision"], source=target["revision"], line="到了。"))
            self.post("/run", fixed["plan"])
            waiting = self.wait_for_run("paused")
        self.assertEqual(speech.call_count, 2)
        self.assertEqual(waiting["director_task"]["id"], failed["director_task"]["id"])
        self.assertEqual(waiting["review"]["narration_pending"], [2])
        self.assertEqual(waiting["outputs"]["voiceover"][0]["content_seconds"], 1)
        self.assertEqual(waiting["outputs"]["video_generation"], state["outputs"]["video_generation"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_overlong_line_at_export_repairs_only_the_referenced_shot(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        s = self.wait_for_run()
        shots = s["outputs"]["storyboard"]
        for row, line in zip(shots, ["", "到站了。下一班车即将进站。", ""]):
            row["dialogue_or_voiceover"] = line
        shots[1]["caption"] = "这里是终点站"
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            for index in (1, 2):
                res = self.client.post(f"{self.path}/footage/{index}?revision={s['revision']}",
                                       files={"file": ("take.mp4", b"clip")})
                self.assertEqual(res.status_code, 200, res.text)
                s = res.json()
        videos = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, clip_in=0, duration=d, version_id=videos[i-1]["version_id"])
                for i, d in [(2, 5), (1, 2), (2, 2)]]
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts))
        plan = self.plan("自动配音，不重拍，导出 MP4", s["revision"])["plan"]
        self.assertFalse(plan["local_speech"])
        self.assertEqual(plan["export_mode"], "narration")
        spoken = []

        def synth(items):
            for item in items:
                spoken.append(item["text"])
                length = 1 if item["text"] == "到站了。" else 3
                with wave.open(str(item["path"]), "wb") as audio:
                    audio.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                    audio.writeframes(b"\x02\0" * 22050 * length)

        def export(files, target, **kwargs):
            target.write_bytes(b"mock delivery")
            return dict(duration_seconds=9)

        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.offline_speech._speak", side_effect=synth), \
                patch("services.project_media.render_local", side_effect=export) as render:
            self.post("/run", plan)
            failed = self.wait_for_run("failed")
            task = failed["director_task"]
            self.assertIn("第 2 镜配音需 3.00 秒", failed["run"]["detail"])
            render.assert_not_called()
            target, = failed["retry_targets"]
            self.assertEqual((target["node"], target["scope"]), ("voiceover", [2]))
            retry = self.plan("只重试失败的步骤", failed["revision"])
            self.assertEqual(retry["scopes"], {"voiceover": [2]})
            timing = retry["retry_voice"]
            self.assertEqual((timing["required_seconds"], timing["available_seconds"]), (3, 2))
            self.assertIn("到站了。", timing["suggestion"])
            self.assertEqual(retry["plan"]["changes"], [])
            payload = dict(revision=failed["revision"], source=target["revision"])
            self.post("/retry-preview", dict(payload, line=" "), status=422)
            # Three seconds fit the five-second shot, but not its second use in the cut.
            trial = self.post("/retry-preview", dict(payload, line="这句还是太长了。"))
            self.post("/run", trial["plan"])
            again = self.wait_for_run("paused")
            self.assertEqual(again["director_task"]["id"], task["id"])
            self.assertIn("第 2 镜配音需", again["run"]["detail"])
            target, = again["retry_targets"]
            self.assertNotEqual(target["revision"], payload["source"])
            payload.update(source=target["revision"], revision=again["revision"])
            fixed = self.post("/retry-preview", dict(payload, line="到站了。"))
            self.assertEqual(fixed["plan"]["changes"], [dict(scene_index=2, field="dialogue_or_voiceover", value="到站了。")])
            self.assertEqual(self.client.get(self.path).json()["revision"], again["revision"])
            self.post("/run", fixed["plan"])
            ready = self.wait_for_run("paused")
            self.assertFalse(ready["retry_targets"])
            self.assertEqual(ready["outputs"]["video_generation"], videos)
            self.assertEqual(ready["outputs"]["storyboard"][1]["caption"], shots[1]["caption"])
            self.assertEqual(ready["outputs"]["voiceover"][1]["source"], "audition")
            self.assertIn("第 2 镜旁白试听定版", str(self.plan("继续", ready["revision"])["goal"]["blockers"]))
            approved = self.post("/review", dict(revision=ready["revision"], target="voiceover",
                                                 scene_index=2, verdict="approved"))
            remaining = self.plan("继续", approved["revision"])
            self.assertEqual(remaining["scopes"], dict(subtitles=[2], timeline=[0], video_integration=[0], asset_management=[0]))
            self.post("/run", remaining["plan"])
            done = self.wait_for_run()
        self.assertEqual(render.call_count, 1)
        self.assertEqual(spoken, [shots[1]["dialogue_or_voiceover"]] * 2 + ["这句还是太长了。", "到站了。"])
        self.assertEqual(done["director_task"]["id"], task["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["video_generation"], videos)
        self.assertEqual(done["outputs"]["timeline"][2]["voice_approval"], approved["voice_approvals"]["2"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
