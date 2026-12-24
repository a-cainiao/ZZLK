"""Exercise the studio HTTP protocol with an isolated store and no external services."""
from __future__ import annotations

import os
import sys
import time
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def speech_fixture(cues, target):
    """Exercise the WAV path on CI without relying on installed language packs."""
    with wave.open(str(target), "wb") as wav:
        wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x08" * round(22050 * cues[-1]["end"]))
    return target


def checked_fixture(root, project, row, ratio, *, cuts=()):
    """The small byte strings in HTTP routing tests are not decodable clips."""
    from services.studio_edit import inspection_ranges, review_covers
    if row["video_url"].startswith("mock://"):
        # Dry runs may temporarily substitute mock clips. Preserve the production
        # distinction between simulated checks and inspected local byte fixtures.
        from services.studio_review import check_clip
        return check_clip(root, project, row, ratio, cuts=cuts)
    rejected = row.get("review", {}).get("verdict") == "rejected"
    visual = "人工通过" if review_covers(row, cuts) else "人工退回" if rejected else "未检查画面"
    return dict(scene_index=row["scene_index"], version_id=row.get("version_id"),
                passed=True, file_status="passed", ranges=inspection_ranges(row, cuts),
                sha256=row.get("sha256"), visual_check=visual, warnings=[], checks=["离线检查"])


class StudioIntegrationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_DB": str(root / "startup.sqlite3"),
            "STUDIO_ENABLE_LLM": "0", "MEDIA_ALLOW_REAL_VIDEO": "0", "MEDIA_ALLOW_REAL_IMAGES": "0",
        }))
        self.enterContext(patch("settings._load_env_files", side_effect=AssertionError("unexpected .env access")))
        from api import studio
        from graphs.studio import DEPS
        from harness.studio import Harness
        from services.studio_store import StudioStore
        from settings import AppSettings

        self.nodes = list(DEPS)
        for module in ("services.media", "services.studio_generation", "services.asset_video", "graphs.loop_graph_retry",
                       "graphs.nodes.generate_ref_images_node"):
            self.enterContext(patch(f"{module}.get_settings", return_value=AppSettings()))
        for method in ("_generate_video_with_volcengine", "_generate_reference_images_with_volcengine"):
            self.enterContext(patch(f"services.media.MediaService.{method}", side_effect=AssertionError("real media")))

        harness = Harness(StudioStore(root / "project.sqlite3"))
        self.enterContext(patch.object(studio, "studio", harness))
        self.addCleanup(harness._tools.shutdown)
        self.addCleanup(harness._workers.shutdown)
        app = FastAPI()
        app.include_router(studio.router)
        self.client = self.enterContext(TestClient(app))
        self.path = "/studio/projects"
        self.initial = self.post("", {"title": "导演集成检查"})
        self.path += "/" + self.initial["id"]

    def post(self, suffix, data, status=200):
        response = self.client.post(self.path + suffix, json=data)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def wait_for_run(self, expected="success"):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = self.client.get(self.path)
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
            run = state["run"]
            if run["status"] != "running":
                self.assertEqual(run["status"], expected, run["detail"])
                return state
            time.sleep(0.02)
        self.fail("工作室任务未在限定时间内完成")

    def plan(self, message, revision=0):
        preview = self.post("/chat", {"revision": revision, "message": message})
        self.assertFalse(preview["real_media"])
        self.assertEqual(preview["errors"], [])
        return preview

    def test_director_scopes_only_requested_frames_on_first_run(self):
        preview = self.plan("做一个15秒的城市夜景宣传视频，设计3个镜头，先生成分镜，然后只给第2个镜头制作首尾帧，暂时不要生成视频")
        self.assertEqual((preview["images"], preview["videos"]), (2, 0))
        self.assertEqual(preview["scopes"]["storyboard"], [1, 2, 3])
        self.assertEqual(preview["scopes"]["asset_binding"], [1, 2, 3])
        self.assertEqual(preview["scopes"]["generate_ref_images"], [2])
        self.post("/run", preview["plan"])
        state = self.wait_for_run()
        frames, = state["outputs"]["generate_ref_images"]
        self.assertEqual(frames["scene_index"], 2)
        self.assertTrue(frames["first_frame_url"].startswith("mock://"))
        self.assertTrue(frames["last_frame_url"].startswith("mock://"))
        self.assertEqual(state["status"]["generate_ref_images"], "partial")
        self.assertNotIn("video_generation", state["outputs"])

    def test_full_pipeline_and_narration_update_keep_unrelated_shots(self):
        plan = self.plan("自动完成整片")["plan"]
        self.assertEqual(plan["nodes"], self.nodes)
        self.post("/run", plan)
        original = self.wait_for_run()
        outputs = original["outputs"]
        self.assertEqual(set(outputs), set(self.nodes))
        self.assertTrue(outputs["asset_management"]["simulated"])
        self.assertTrue(all(item["video_url"].startswith("mock://") for item in outputs["video_generation"]))
        self.assertEqual(outputs["timeline"][-1]["end"], 15)
        patch_plan = self.plan("只重配第2镜的旁白，不改画面", original["revision"])["plan"]
        self.assertEqual(patch_plan["nodes"], ["voiceover"])
        self.assertTrue(patch_plan["local_speech"])
        with patch("services.project_media.synthesize_narration", side_effect=speech_fixture) as synth:
            self.post("/run", patch_plan)
            updated = self.wait_for_run()
            synth.assert_called_once()
        self.assertEqual(updated["director_task"]["deliverable"], "audition")
        self.assertEqual(updated["director_task"]["status"], "completed")
        for key in ("video_generation", "generate_ref_images", "quality_check"):
            self.assertEqual(updated["outputs"][key], outputs[key])
        old, new = outputs["voiceover"], updated["outputs"]["voiceover"]
        self.assertTrue(new[1]["audio_url"].startswith("studio-speech://"))
        self.assertEqual([old[0], old[2]], [new[0], new[2]])
        self.assertNotEqual(old[1]["audio_url"], new[1]["audio_url"])
        self.assertEqual(updated["valid"]["subtitles"], [1, 3])
        self.assertEqual(updated["status"]["timeline"], "stale")

    def test_design_review_and_settings_are_separate_from_generation(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        original = self.wait_for_run()
        review = self.post("/chat", {"revision": original["revision"], "message": "每个镜头都需要首尾帧吗？"})["project"]
        self.assertIn("按建议为 3 张", review["history"][-1]["content"])
        self.assertEqual(original["outputs"], review["outputs"])
        config = self.plan("第2镜用首尾帧，其余只用首帧", review["revision"])
        self.assertEqual((config["images"], config["videos"], config["models"], config["scopes"]), (0, 0, {}, {}))
        self.assertEqual([r["count"] for r in config["frame_plan"].values()], [1, 2, 1])
        self.post("/run", {**config["plan"], "nodes": ["generate_ref_images"]}, status=422)
        self.post("/run", {**config["plan"], "settings": {**config["plan"]["settings"], "voiceover": False}}, status=422)
        configured = self.post("/run", config["plan"])
        self.assertEqual(original["outputs"], configured["outputs"])
        self.assertEqual(original["logs"], configured["logs"])
        self.assertEqual(configured["settings"]["frame_overrides"], {"2": "first_last_frame"})
        estimate = self.plan("生成参考帧，不生成视频", configured["revision"])
        self.assertEqual(estimate["images"], 4)
        self.assertEqual(estimate["scopes"]["generate_ref_images"], [1, 2, 3])
        self.assertEqual(estimate["frame_plan"]["2"]["binding_state"], "planned")
        self.post("/run", estimate["plan"])
        finished = self.wait_for_run()
        refs = finished["outputs"]["generate_ref_images"]
        self.assertEqual([bool(r["last_frame_url"]) for r in refs], [False, True, False])
        for row in refs:
            summary = estimate["frame_plan"][str(row["scene_index"])]
            self.assertEqual(row["matched_elements"], summary["asset_names"])
            self.assertEqual(row["generation_metadata"]["reference_frame_mode"], summary["mode"])
            self.assertEqual(bool(row["last_frame_url"]), "last_frame" in row["generation_metadata"]["prompts"])
        single = self.plan("第2镜用首帧", finished["revision"])
        self.assertEqual(list(single["frame_plan"]), ["2"])
        self.post("/preview", {**single["plan"], "settings": {**single["plan"]["settings"],
                           "frame_overrides": {"1": "first_last_frame"}}}, status=422)
        edited = self.post("/run", single["plan"])
        self.assertEqual(edited["valid"]["generate_ref_images"], [1, 2, 3])
        self.assertEqual(edited["outputs"]["generate_ref_images"], refs)

    def test_explicit_elements_control_prompts_and_warn_on_gaps(self):
        self.post("/run", self.plan("先做分镜")["plan"])
        original = self.wait_for_run()
        element, = original["element_catalog"]
        shots = original["outputs"]["storyboard"]
        shots[0]["element_ids"] = ["missing"]
        self.post("/edit/storyboard", {"revision": original["revision"], "value": shots}, status=422)
        for shot in shots:
            shot["element_ids"] = []
        unbound = self.post("/edit/storyboard", {"revision": original["revision"], "value": shots})
        self.assertTrue(any("未使用的要素" in w for w in unbound["review"]["warnings"]))
        shots[1]["element_ids"] = [element["id"]]
        shots[1].update(first_frame_intent="一只空杯", last_frame_intent="水杯已经装满")
        updated = self.post("/edit/storyboard", {"revision": unbound["revision"], "value": shots})
        self.assertEqual([row["count"] for row in updated["shot_design"]], [1, 2, 1])
        self.assertFalse(any("未使用的要素" in w for w in updated["review"]["warnings"]))
        self.assertTrue(any("第 1 镜未关联" in w for w in updated["review"]["warnings"]))
        plan = self.plan("只给第1、2镜生成参考图", updated["revision"])
        self.assertEqual(plan["images"], 3)
        self.assertFalse(plan["frame_plan"]["1"]["asset_names"])
        self.assertEqual(plan["frame_plan"]["2"]["asset_names"], [element["name"]])
        self.post("/run", plan["plan"])
        finished = self.wait_for_run()
        first, second = finished["outputs"]["generate_ref_images"]
        self.assertFalse(first["matched_elements"])
        self.assertEqual(second["matched_elements"], [element["name"]])
        self.assertIn(element["description"], second["generation_metadata"]["prompts"]["first_frame"])
        self.assertIn("一只空杯", second["generation_metadata"]["prompts"]["first_frame"])
        self.assertIn("水杯已经装满", second["generation_metadata"]["prompts"]["last_frame"])
        preview = self.plan("只做第2镜的参考图", finished["revision"])
        self.assertEqual(preview["frame_plan"]["2"]["binding_state"], "ready")

    def test_auto_stays_within_preview_and_recalculates_at_a_breakpoint(self):
        from tools.production import TOOLS, storyboard
        def needs_end_frame(task):
            shots = storyboard(task)
            shots[1].update(frame_recommendation="first_last_frame", frame_reason="需精确控制水位")
            return shots
        plan = self.plan("生成全部参考帧，不生成视频")
        self.assertEqual(plan["images"], 3)
        self.assertTrue(all(row["binding_state"] == "pending" for row in plan["frame_plan"].values()))
        with patch.dict(TOOLS, storyboard=needs_end_frame):
            self.post("/run", plan["plan"])
            first = self.wait_for_run()
            self.assertFalse(any(r["last_frame_url"] for r in first["outputs"]["generate_ref_images"]))
            self.assertEqual(first["shot_design"][1]["recommended"], "first_last_frame")
            next_plan = self.post("/preview", {"nodes": ["video_generation"], "settings": first["settings"],
                                               "revision": first["revision"]})
            self.assertEqual(next_plan["frame_plan"]["2"]["mode"], "first_frame_only")
            self.assertEqual(next_plan["images"], 0)
            self.post("/run", {**plan["plan"], "revision": first["revision"], "pause_after": "storyboard"})
            paused = self.wait_for_run("paused")
        retry = self.post("/resume-preview", {"revision": paused["revision"]})
        self.assertEqual(retry["images"], 4)
        self.assertEqual(retry["frame_plan"]["2"]["reason"], "需精确控制水位")

    def test_add_end_only_reuses_valid_first_and_never_expands_to_a_pair(self):
        self.post("/run", self.plan("只做第2镜首帧，不生成视频")["plan"])
        original = self.wait_for_run()
        first = original["outputs"]["generate_ref_images"][0]["first_frame_url"]
        missing = self.post("/chat", {"revision": original["revision"], "message": "只给第1镜补尾帧"})
        self.assertIn("有效首帧", missing["errors"][0])
        self.assertEqual(missing["images"], 0)
        self.post("/run", missing["plan"], status=422)
        config = self.plan("第2镜改用首尾帧", original["revision"])
        self.assertTrue(config["plan"]["configure_frames"])
        self.assertEqual(config["images"], 0)
        configured = self.post("/run", config["plan"])
        self.assertEqual(configured["retained_first"], [2])
        self.assertFalse(configured["valid"]["generate_ref_images"])
        preview = self.plan("只给第2镜补尾帧", configured["revision"])
        self.assertTrue(preview["plan"]["tail_only"])
        self.assertEqual(preview["frame_plan"]["2"]["reuse_first_url"], first)
        self.assertEqual((preview["images"], preview["videos"]), (1, 0))
        blocked = self.post("/preview", {**preview["plan"], "real_images": True})
        self.assertIn("真实首帧", blocked["errors"][0])
        self.assertFalse(blocked["confirmation"])
        self.post("/run", preview["plan"])
        completed = self.wait_for_run()
        result, = completed["outputs"]["generate_ref_images"]
        self.assertEqual(result["first_frame_url"], first)
        self.assertTrue(result["last_frame_url"].startswith("mock://"))
        self.assertEqual(list(result["generation_metadata"]["prompts"]), ["last_frame"])
        self.assertEqual(completed["valid"]["generate_ref_images"], [2])
        self.assertFalse(completed["retained_first"])
        repeated = self.plan("只给第2镜补尾帧", completed["revision"])
        self.assertEqual(repeated["images"], 0)
        self.assertFalse(repeated["scopes"])

    def test_visual_edits_invalidate_retained_frames_and_inferred_anchors_not_voice(self):
        self.post("/run", self.plan("自动完成整片")["plan"])
        original = self.wait_for_run()
        config = self.plan("第2镜用首尾帧", original["revision"])
        configured = self.post("/run", config["plan"])
        self.assertEqual(configured["retained_first"], [2])
        shots = configured["outputs"]["storyboard"]
        shots[1]["ai_visual_prompt"] = "一只空茶杯"
        edited = self.post("/edit/storyboard", {"revision": configured["revision"], "value": shots})
        self.assertFalse(edited["retained_first"])
        self.assertEqual(edited["valid"]["voiceover"], [1, 2, 3])
        preview = self.post("/chat", {"revision": edited["revision"], "message": "只给第2镜补尾帧"})
        self.assertIn("有效首帧", preview["errors"][0])
        self.assertEqual(preview["images"], 0)

    def test_breakpoint_resume_and_restore_as_a_new_version(self):
        plan = self.plan("执行全流程")["plan"]
        self.post("/run", {**plan, "pause_after": "storyboard"})
        paused = self.wait_for_run("paused")
        self.assertIn("storyboard", paused["outputs"])
        self.assertNotIn("voiceover", paused["outputs"])
        self.assertEqual(paused["run"]["pending"], self.nodes[5:])
        chat = self.plan("继续", paused["revision"])
        self.assertEqual(chat["plan"]["nodes"], paused["run"]["pending"])
        self.post("/resume", {"revision": paused["revision"]})
        complete = self.wait_for_run()
        self.assertEqual(complete["history"], paused["history"])
        self.assertEqual([row["node"] for row in complete["logs"]].count("storyboard"), 1)
        versions = self.client.get(self.path + "/versions").json()
        self.assertIn(paused["revision"], [row["revision"] for row in versions])
        restored = self.post(f"/restore/{paused['revision']}", {"revision": complete["revision"]})
        self.assertGreater(restored["revision"], complete["revision"])
        self.assertIsNone(restored["run"])
        self.assertEqual(restored["outputs"], paused["outputs"])
        self.post("/run", plan, status=409)

    def test_breakpoint_manual_script_change_then_continue_uses_new_input(self):
        plan = self.plan("执行全流程")["plan"]
        self.post("/run", {**plan, "pause_after": "story_gen"})
        state = self.wait_for_run("paused")
        changed = self.post("/edit/story_gen", {"revision": state["revision"],
                                                 "value": "青山如黛。货船缓缓驶过。江边灯火明亮。"})
        self.assertEqual(changed["run"]["status"], "paused")
        self.assertTrue(changed["run"]["edited"])
        preview = self.plan("继续", changed["revision"])
        self.assertNotIn("story_gen", preview["scopes"])
        self.post("/run", preview["plan"])
        finished = self.wait_for_run()
        self.assertIn("货船缓缓驶过", finished["outputs"]["storyboard"][1]["description"])
        self.assertEqual(finished["status"]["asset_management"], "success")

    def test_memory_is_scoped_and_used_in_creation(self):
        state = self.post("/chat", {"revision": 0, "message": "记住：全片采用冷色调"})["project"]
        self.assertEqual(state["memory"], ["全片采用冷色调"])
        self.assertFalse(state["outputs"])
        self.post("/run", self.plan("先做分镜", state["revision"])["plan"])
        state = self.wait_for_run()
        url = self.path + "/trace/" + str(state["logs"][-1]["revision"])
        self.assertEqual(self.client.get(url).json()["inputs"]["_memory"], ["全片采用冷色调"])
        revised = self.post("/chat", {"revision": state["revision"], "message": "删除第1条记忆"})["project"]
        self.assertEqual(revised["memory"], [])
        self.assertEqual(revised["outputs"], state["outputs"])
        self.assertTrue(revised["review"]["advice"])

    def test_standalone_voice_take_and_srt_need_no_video(self):
        def voice(cues, path):
            self.assertEqual(len(cues), 1)
            self.assertEqual(cues[0]["start"], 0)
            speech_fixture(cues, path)

        self.post("/run", self.plan("先给所有镜头做字幕")["plan"])
        state = self.wait_for_run()
        self.assertNotIn("video_generation", state["outputs"])
        download = self.client.get(self.path + "/subtitles.srt")
        self.assertEqual(download.status_code, 200)
        self.assertIn("00:00:10,000 --> 00:00:15,000", download.text)
        preview = self.plan("试听第二镜的旁白", state["revision"])
        self.assertTrue(preview["plan"]["local_speech"])
        self.assertEqual(preview["scopes"], {"voiceover": [2]})
        with patch("services.project_media.synthesize_narration", side_effect=voice):
            self.post("/run", preview["plan"])
            take = self.wait_for_run()
        url = take["outputs"]["voiceover"][1]["audio_url"]
        self.assertTrue(url.startswith("studio-speech://"))
        sound = self.client.get(self.path + "/media/" + url.split("//")[1]).content
        self.assertEqual((sound[:4], sound[8:12]), (b"RIFF", b"WAVE"))
        self.assertEqual(take["outputs"]["voiceover"][1]["file_bytes"], len(sound))
        self.assertEqual(take["outputs"]["voiceover"][1]["content_seconds"], 5)
        self.assertEqual(self.client.get(self.path + "/subtitles.srt").status_code, 422)
        self.assertEqual(take["valid"]["subtitles"], [1,3])

    def test_shot_checkpoints_skip_completed_audio_and_resume_next_shot(self):
        from services.project_media import voice_tracks
        self.enterContext(patch("services.project_media.synthesize_narration", side_effect=speech_fixture))
        observed = []

        def speech(root, project, rows):
            one, = rows
            observed.append(one["scene_index"])
            if observed == [1, 2]:
                raise ValueError("模拟本机语音包故障")
            voice_tracks(root, project, rows)

        plan = self.plan("为全部镜头离线配音")["plan"]
        with patch("tools.production.voice_tracks", side_effect=speech):
            self.post("/run", plan)
            state = self.wait_for_run("failed")
            self.assertEqual(state["valid"]["voiceover"], [1])
            self.assertEqual(state["run"]["remaining"]["voiceover"], [2,3])
            next_run = self.post("/resume-preview", {"revision": state["revision"]})
            self.assertEqual(next_run["scopes"], {"voiceover": [2,3]})
            self.post("/run", next_run["plan"])
            state = self.wait_for_run()
        self.assertEqual(observed, [1,2,2,3])
        self.assertEqual(state["valid"]["voiceover"], [1,2,3])

    def test_dialog_edits_the_exact_text_and_keeps_the_original_visual_branch(self):
        self.post("/run", self.plan("执行全流程")["plan"])
        original = self.wait_for_run()
        preview = self.plan("把第2镜的旁白改成“夜色里，风也慢了。”，画面别动", original["revision"])
        self.assertEqual(preview["plan"]["nodes"], ["voiceover", "subtitles"])
        self.assertEqual(preview["scopes"], {"voiceover": [2], "subtitles": [2]})
        self.post("/run", preview["plan"])
        new = self.wait_for_run()
        for key in ["video_generation", "quality_check", "generate_ref_images", "asset_binding"]:
            self.assertEqual(original["outputs"][key], new["outputs"][key])
        self.assertEqual(new["outputs"]["subtitles"][1]["text"], "夜色里，风也慢了。")
        self.assertEqual(new["outputs"]["storyboard"][1]["dialogue_or_voiceover"], "夜色里，风也慢了。")
        self.assertEqual(new["status"]["timeline"], "stale")
        edit = self.plan("第3镜运镜改成缓慢推进", new["revision"])
        self.assertEqual(edit["plan"]["nodes"], [])
        revised = self.post("/run", edit["plan"])
        self.assertEqual(revised["outputs"]["storyboard"][2]["camera_movement"], "缓慢推进")
        self.assertEqual(revised["valid"]["generate_ref_images"], [1, 2])

    def test_reuse_keeps_completed_shots_and_missing_shots_are_not_rebilled(self):
        self.post("/run", self.plan("只做第2镜的首尾帧")["plan"])
        first = self.wait_for_run()
        initial = first["outputs"]["generate_ref_images"][0]
        estimate = self.plan("继续自动完成整片", first["revision"])
        self.assertEqual(estimate["scopes"]["generate_ref_images"], [1, 3])
        self.assertEqual(estimate["images"], 2)  # Shot 2's pair did not change shots 1 and 3.
        self.post("/run", estimate["plan"])
        result = self.wait_for_run()
        self.assertEqual(result["outputs"]["generate_ref_images"][1], initial)
        self.assertEqual(result["status"]["asset_management"], "success")

    def upload_test_image(self, variant=0):
        import base64
        fixture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII=")
        if variant:
            import zlib
            # Different valid PNG files with the same tiny fixture pixel.
            data = b"tEXtView\0" + str(variant).encode()
            chunk = (len(data) - 4).to_bytes(4) + data + zlib.crc32(data).to_bytes(4)
            fixture = fixture[:-12] + chunk + fixture[-12:]
        response = self.client.post(self.path+"/images", files={"file": ("test.png", fixture, "image/png")})
        self.assertEqual(response.status_code, 200, response.text)
        key = response.json()["key"]
        self.assertEqual(self.client.get(self.path+"/images/"+key).content, fixture)
        return key

    def save_card(self, state, name, kind="role", aliases=None, key="", **kwargs):
        card = dict(name=name, kind=kind, aliases=aliases or [], locked=True, match_mode="auto")
        if key:
            card["references"] = [dict(key=key, view="三视图" if kind == "role" else "空间全景")]
        card.update(kwargs)
        return self.post("/assets", dict(revision=state["revision"], card=card))

    def test_director_casts_named_leads_and_existing_home_then_collects_only_missing(self):
        pixel = self.upload_test_image()
        s = self.save_card(self.initial, "沈舟", aliases=["男主"], key=pixel, look="青衫")
        s = self.save_card(s, "陆宅", "scene", ["老宅"], pixel, description="两层院落，西侧有月门")
        s = self.save_card(s, "许叔", aliases=["管家"])
        s = self.save_card(s, "柳青", aliases=["女主角"], locked=False)
        preview = self.plan("生成男女主角在老宅的打戏，先做素材绑定，不生成视频", s["revision"])
        self.assertEqual(preview["plan"]["nodes"], self.nodes[:6])
        self.assertIn("沈舟、陆宅", preview["plan"]["reply"])
        self.assertNotIn("柳青", preview["plan"]["reply"])
        self.post("/run", preview["plan"])
        state = self.wait_for_run()
        script = state["outputs"]["story_gen"]
        for name in ("沈舟", "女主角", "陆宅"):
            self.assertIn(name, script)
        self.assertNotIn("许叔", script)
        plan = {r["name"]: r for r in state["asset_plan"]}
        self.assertEqual(plan["沈舟"]["suggested_views"], [])
        self.assertEqual(plan["陆宅"]["status"], "ready")
        self.assertEqual(plan["女主角"]["status"], "draft")
        self.assertEqual(plan["陆宅"]["scene_indexes"], [1, 2, 3])
        for shot in state["shot_design"]:
            self.assertEqual(shot["reference_count"], 1)
            self.assertEqual(shot["asset_names"], ["沈舟", "陆宅", "女主角"])
        report = self.post("/chat", dict(revision=state["revision"], message="检查素材库还缺哪些三视图"))["project"]
        self.assertIn("正面、侧面、背面", report["history"][-1]["content"])
        self.assertFalse(report["outputs"].get("generate_ref_images"))

    def test_collecting_script_drafts_is_explicit_and_idempotent(self):
        s = self.post("/edit/story_gen", {"revision": 0, "value": "男主和女主走回老宅。男主停在老宅门前。老宅静了下来。"})
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:6]))
        state = self.wait_for_run()
        self.assertEqual(state["assets"], [])
        ids = [r["element_id"] for r in state["asset_plan"] if r["status"] == "missing"]
        self.assertEqual(len(ids), 3)
        saved = self.post("/assets/collect", dict(revision=state["revision"], element_ids=ids))
        self.assertEqual(state["valid"], saved["valid"])
        self.assertEqual(saved["outputs"], state["outputs"])
        self.assertEqual([c["name"] for c in saved["assets"]], ["男主", "女主", "老宅"])
        self.assertTrue(all(not c["locked"] and c["match_mode"] == "auto" for c in saved["assets"]))
        self.assertNotIn("男主", saved["assets"][2]["description"])
        self.assertNotIn("走回", saved["assets"][0]["description"])
        self.assertTrue(all(row["status"] == "draft" for row in saved["asset_plan"]))
        self.post("/assets/collect", dict(revision=saved["revision"], element_ids=ids), status=422)
        old = saved["assets"][0]
        new = self.save_card(saved, "男主", id=old["id"], key=self.upload_test_image())
        self.assertEqual(new["valid"]["asset_binding"], [3])
        self.assertEqual(new["valid"]["storyboard"], [1, 2, 3])
        self.assertEqual(new["shot_design"][2]["asset_names"], ["老宅"])
        self.assertEqual(new["shot_design"][2]["asset_ids"], [])
        first = new["shot_design"][0]
        self.assertEqual(first["asset_ids"], [old["id"]])
        self.assertEqual(first["reference_count"], 1)

    def test_cast_and_location_previews_use_the_same_views_as_the_saved_shot(self):
        sheet, front, detail, outside, inside, yard = [self.upload_test_image(i) for i in range(6)]
        s = self.save_card(self.initial, "苏晴", aliases=["女主"], references=[
            dict(key=front, view="正面全身"), dict(key=sheet, view="三视图"), dict(key=detail, view="面部特写")])
        s = self.save_card(s, "竹园", "scene", ["老宅", "女主的家", "庭院"], references=[
            dict(key=outside, view="外立面"), dict(key=inside, view="室内全景"), dict(key=yard, view="庭院全景")])
        s = self.post("/edit/story_gen", dict(revision=s["revision"],
            value="女主站在老宅门前。女主的家室内空无一人。庭院里女主面部特写。"))
        self.post("/run", dict(revision=s["revision"], nodes=self.nodes[3:5], settings=s["settings"]))
        state = self.wait_for_run()
        plan = dict(revision=state["revision"], settings=s["settings"], nodes=["asset_binding"])
        inputs = [[sheet, outside], [inside], [sheet, detail, yard]]
        binding = self.post("/preview", plan)
        self.assertEqual((binding["images"], binding["videos"]), (0, 0))
        self.assertEqual([r["key"] for r in binding["binding_plan"][1]["reference_inputs"]], [inside])
        self.assertEqual(binding["binding_plan"][1]["asset_names"], ["竹园"])
        plan["nodes"].append("generate_ref_images")
        preview = self.post("/preview", plan)
        self.post("/run", plan)
        result = self.wait_for_run()
        for i, expected in enumerate(inputs, start=1):
            frame = preview["frame_plan"][str(i)]
            self.assertEqual(frame["reference_inputs"], binding["binding_plan"][i-1]["reference_inputs"])
            self.assertEqual([r["key"] for r in frame["reference_inputs"]], expected)
            saved = result["outputs"]["generate_ref_images"][i-1]
            self.assertEqual([r["key"] for a in saved["bindings"] for r in a["references"]], expected)
            self.assertEqual(saved["generation_metadata"]["asset_reference_count"], len(expected))
        self.assertNotIn("苏晴", result["outputs"]["generate_ref_images"][1]["generation_metadata"]["prompts"]["first_frame"])
        self.assertEqual(len(result["assets"][0]["references"]), 3)
        self.assertEqual(len(result["assets"][1]["references"]), 3)

    def test_home_aliases_do_not_cast_the_owner_or_mix_up_residences(self):
        man, woman, house, flat = [self.upload_test_image(i) for i in range(4)]
        s = self.save_card(self.initial, "沈舟", aliases=["男主"], key=man)
        s = self.save_card(s, "柳青", aliases=["女主角"], key=woman)
        s = self.save_card(s, "沈宅", "scene", ["男主的家", "沈舟的家"], house)
        s = self.save_card(s, "柳宅", "scene", ["女主的家"], flat)
        for action in ("男主经常居住的房子", "男主角的家", "沈舟常住的房子", "男主家空镜", "男主沈舟的家"):
            links = self.post("/assets/match", dict(revision=s["revision"], action=action))
            self.assertEqual(links, dict(card_ids=[s["assets"][2]["id"]], notes=[]), action)
        script = "男主经常居住的房子空无一人。沈舟不在家，女主来到男主家门前。女主角的家空镜。"
        s = self.post("/edit/story_gen", dict(revision=s["revision"], value=script))
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:7]))
        result = self.wait_for_run()
        self.assertEqual(result["outputs"]["story_gen"], script)
        self.assertEqual([r["asset_names"] for r in result["shot_design"]],
                         [["沈宅"], ["柳青", "沈宅"], ["柳宅"]])
        self.assertEqual([[r["key"] for r in shot["reference_inputs"]] for shot in result["shot_design"]],
                         [[house], [woman, house], [flat]])
        self.assertEqual(len(result["asset_plan"]), 3)
        self.assertTrue(all(row["status"] == "ready" for row in result["asset_plan"]))

    def test_different_views_of_one_home_stay_on_one_card(self):
        views = ["庭院全景", "书房", "卧室", "室内全景"]
        refs = [dict(key=self.upload_test_image(i), view=view) for i, view in enumerate(views)]
        s = self.save_card(self.initial, "沈宅", "scene", ["老宅"], references=refs)
        action = "老宅的庭院里飘着细雨。老宅的书房里亮起灯。老宅卧室空镜。"
        links = self.post("/assets/match", dict(revision=s["revision"], action=action))
        self.assertEqual(links, dict(card_ids=[s["assets"][0]["id"]], notes=[]))
        s = self.post("/edit/story_gen", dict(revision=s["revision"], value=action))
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:6]))
        result = self.wait_for_run()
        item, = result["asset_plan"]
        self.assertEqual((item["name"], item["scene_indexes"]), ("沈宅", [1, 2, 3]))
        for shot, ref in zip(result["outputs"]["asset_binding"], refs):
            location, = shot["assets"]
            self.assertEqual(location["references"], [ref])

    def test_outfit_changes_use_the_shot_and_ambiguous_cuts_keep_the_identity(self):
        blue, white, female = [self.upload_test_image(i) for i in range(3)]
        s = self.save_card(self.initial, "沈舟", aliases=["男主"], look="青衫", key=blue)
        s = self.save_card(s, "沈舟", aliases=["男主"], look="白衣", key=white)
        s = self.save_card(s, "柳青", aliases=["女主"], key=female)
        s = self.post("/edit/story_gen", dict(revision=s["revision"],
            value="沈舟身穿青衫站在左侧，女主在右侧。男主换上白衣，女主转身。沈舟离开，女主穿青衫。"))
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:5]))
        s = self.wait_for_run()
        actor, = [r for r in s["asset_plan"] if r["name"] == "沈舟"]
        self.assertEqual(actor["conflicts"], [3])
        self.assertEqual(actor["matched_ids"], [a["id"] for a in s["assets"][:2]])
        self.assertEqual([r["key"] for r in s["shot_design"][0]["reference_inputs"]], [blue, female])
        self.assertEqual([r["key"] for r in s["shot_design"][1]["reference_inputs"]], [white, female])
        self.assertIn("白衣", str(s["shot_design"][1]["reference_inputs"]))
        s = self.save_card(s, "沈舟", id=s["assets"][0]["id"], aliases=["男主"], look="青衫",
                           key=blue, match_mode="fixed", scene_indexes=[1, 3])
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[5:7]))
        s = self.wait_for_run()
        actors = [r["assets"][0] for r in s["outputs"]["asset_binding"]]
        self.assertEqual([a["look"] for a in actors], ["青衫", "白衣", "青衫"])
        self.assertEqual(len({a["character_id"] for a in actors}), 1)
        prompt = s["outputs"]["generate_ref_images"][1]["generation_metadata"]["prompts"]["first_frame"]
        self.assertIn("沈舟：剧本中称为男主", prompt)
        self.assertIn("柳青：剧本中称为女主", prompt)
        self.assertNotIn("青衫", prompt)

    def test_new_outfit_can_borrow_a_confirmed_identity_without_sharing_wardrobe(self):
        blue, white, other = [self.upload_test_image(i) for i in range(3)]
        s = self.save_card(self.initial, "沈舟", look="青衫", key=blue)
        s = self.save_card(s, "柳青", key=other)
        s = self.save_card(s, "沈舟", look="黑袍", locked=False)
        original, stranger, target = s["assets"]
        self.assertEqual(original["character_id"], target["character_id"])
        self.assertNotEqual(original["look_id"], target["look_id"])
        data = dict(revision=s["revision"], card_id=target["id"], view="三视图")
        estimate = self.post("/asset-image/preview", data)
        self.assertEqual(estimate["references"], [blue])
        self.assertEqual(estimate["source_label"], "沈舟 · 青衫 · v1")
        self.assertIn("只展示新造型", estimate["prompt"])
        self.assertIn("黑袍", estimate["prompt"])
        self.assertEqual(self.post("/asset-image/preview", dict(data, identity_source=""))["input_count"], 0)
        self.post("/asset-image/preview", dict(data, identity_source=stranger["id"]), status=422)
        self.assertEqual(self.client.get(self.path).json(), s)
        s = self.save_card(s, "沈舟", look="白衣", key=white)
        data["revision"] = s["revision"]
        self.assertEqual(self.post("/asset-image/preview", data)["references"], [])
        chosen = self.post("/asset-image/preview", dict(data, identity_source=s["assets"][-1]["id"]))
        self.assertEqual(chosen["references"], [white])
        self.assertEqual(s["assets"][2]["references"], [])
        self.assertEqual(s["assets"][0], original)

    def test_design_inputs_remain_separate_from_shots_clips_and_locked_versions(self):
        sheet, face, coat, body = [self.upload_test_image(i) for i in range(4)]
        card = dict(name="沈舟", kind="role", locked=True, match_mode="auto", aliases=["男主"],
                    references=[dict(key=sheet, view="三视图")])
        s = self.post("/assets", dict(revision=0, card=card))
        card["id"] = s["assets"][0]["id"]
        s = self.post("/edit/story_gen", dict(revision=s["revision"], value="沈舟走进老宅。沈舟端起茶杯。庭院空无一人。"))
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:6]))
        before = self.wait_for_run()
        self.assertEqual(before["valid"]["asset_binding"], [1, 2, 3])
        guides = [dict(key=face, parts=["脸型", "发型"], note="只用下颌线和发际线"),
                  dict(key=coat, parts=["服装"], note="领口的刺绣保留"), dict(key=body, parts=["体型"], note="")]
        s = self.post("/assets", dict(revision=before["revision"], card=card, guides=guides))
        self.assertEqual(s["artwork_guides"], {card["id"]: guides})
        for field in ("assets", "valid", "outputs", "run", "shot_design", "asset_plan"):
            self.assertEqual(s[field], before[field], field)
        query = dict(revision=s["revision"], card_id=card["id"], view="三视图")
        preview = self.post("/asset-image/preview", query)
        self.assertEqual(preview["references"], [face, coat, body, sheet])
        self.assertEqual([i["source"] for i in preview["inputs"]], ["guide"] * 3 + ["card"])
        for phrase in ("图片1仅参考脸型、发型", "只用下颌线和发际线", "图片2仅参考服装", "领口的刺绣保留",
                       "图片3仅参考体型", "图片4为本素材已有基准图", "同一个人"):
            self.assertIn(phrase, preview["prompt"])
        self.assertEqual(self.post("/asset-image/preview", dict(query, use_card_references=False))["references"],
                         [face, coat, body])
        self.assertEqual(self.client.get(self.path).json(), s)
        direct = self.post("/asset-video/preview", dict(revision=s["revision"], card_ids=[card["id"]],
                                                        action="沈舟走入庭院", duration=5))
        self.assertEqual(direct["references"], [sheet])
        self.assertNotIn("刺绣", direct["prompt"])
        via_chat = self.post("/chat", dict(revision=s["revision"], message="预览沈舟三视图"))
        self.assertEqual(via_chat["design"]["inputs"], preview["inputs"])
        self.assertEqual(via_chat["design"]["revision"], via_chat["project"]["revision"])
        # Reusing an adopted image for just the face sends it once, with its explicit assignment.
        s = self.post("/assets", dict(revision=via_chat["project"]["revision"], card=card,
                                      guides=[dict(key=sheet, parts=["脸型"])]))
        dedup = self.post("/asset-image/preview", dict(query, revision=s["revision"]))
        self.assertEqual(dedup["references"], [sheet])
        self.assertEqual(dedup["inputs"][0]["label"], "脸型")
        self.assertNotIn("本素材已有基准图", dedup["prompt"])
        s = self.post("/assets", dict(revision=s["revision"], card=card, guides=[]))
        self.assertNotIn(card["id"], s["artwork_guides"])
        self.assertEqual(s["assets"], before["assets"])
        self.assertEqual(s["valid"], before["valid"])
        self.assertEqual(s["outputs"], before["outputs"])

    def test_artwork_guide_validation_is_atomic_and_project_scoped(self):
        image = self.upload_test_image()
        card = dict(name="林宅", kind="scene", match_mode="auto")
        good = dict(key=image, parts=["空间布局", "建筑外观"], note="三进院落")
        other = self.client.post("/studio/projects", json={"title": "空项目"}).json()
        wrong = self.client.post("/studio/projects/" + other["id"] + "/assets",
                                 json=dict(revision=0, card=card, guides=[good]))
        self.assertEqual(wrong.status_code, 422)
        for invalid in ([good, good], [dict(good, parts=[])], [dict(good, parts=["整体", "陈设"])],
                        [dict(good, parts=["服装"])], [dict(good, parts=["材质", "材质"])],
                        [dict(good, key="https://example.org/face.png")], [dict(good, note="字" * 201)]):
            self.post("/assets", dict(revision=0, card=card, guides=invalid), status=422)
        self.assertEqual(self.client.get(self.path).json(), self.initial)
        s = self.post("/assets", dict(revision=0, card=card, guides=[good]))
        card["id"] = s["assets"][0]["id"]
        self.assertFalse(s["assets"][0]["references"])
        draft = dict(revision=s["revision"], card_id=card["id"], view="空间全景")
        self.post("/asset-image/preview", dict(draft, guides=[]), status=422)
        design = self.post("/asset-image/preview", draft)
        self.assertEqual(design["references"], [image])
        self.assertIn("无人空景", design["prompt"])
        self.assertIn("图片1仅参考空间布局、建筑外观", design["prompt"])
        self.assertNotIn("脸型", design["prompt"])
        saved = self.post("/assets", dict(revision=s["revision"], card=dict(card, locked=True)))
        self.assertEqual(saved["artwork_guides"][card["id"]], [good])
        destination = "/studio/projects/" + other["id"]
        copied = self.client.post(destination + "/assets/copy", json=dict(revision=0, source=s["id"],
                                  source_revision=saved["revision"], card_ids=[card["id"]])).json()
        self.assertNotIn(image, str(copied))
        self.assertEqual(self.client.get(destination + "/images/" + image).status_code, 404)
        removed = self.post("/assets", dict(revision=saved["revision"], card=card, remove=True))
        self.assertNotIn(card["id"], removed["artwork_guides"])

    def test_design_guides_override_matching_old_outfit_without_leaking_into_the_new_look(self):
        identity, outfit = self.upload_test_image(0), self.upload_test_image(1)
        s = self.save_card(self.initial, "沈舟", key=identity, look="白衣")
        s = self.post("/assets", dict(revision=s["revision"], card=dict(name="沈舟", kind="role", look="青衫"),
                                      guides=[dict(key=outfit, parts=["服装"])]))
        data = dict(revision=s["revision"], card_id=s["assets"][-1]["id"], view="三视图")
        result = self.post("/asset-image/preview", data)
        self.assertEqual(result["references"], [outfit, identity])
        self.assertEqual(result["source_label"], "沈舟 · 白衣 · v1")
        self.assertIn("图片1仅参考服装", result["prompt"])
        self.assertIn("图片2为同一角色先前的定妆照", result["prompt"])
        self.assertEqual(self.post("/asset-image/preview", dict(data, identity_source=""))["references"], [outfit])
        self.assertEqual(s["assets"][-1]["references"], [])

    def test_new_novel_names_override_generic_titles_in_existing_library(self):
        s = self.save_card(self.initial, "林舟", aliases=["男主"], key=self.upload_test_image())
        s = self.save_card(s, "闻雨", aliases=["女主角"])
        s = self.post("/edit/story_gen", dict(revision=s["revision"],
            value="男主顾宁和女主白露在老宅相遇。男主角站在屋外。女主的家空无一人。"))
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:6]))
        result = self.wait_for_run()
        self.assertEqual([s["asset_names"] for s in result["shot_design"]],
                         [["顾宁", "白露", "老宅"], ["顾宁"], ["女主的家"]])
        self.assertTrue(all(not s["asset_ids"] for s in result["shot_design"]))
        self.assertTrue(all(row["status"] == "missing" for row in result["asset_plan"]))

    def test_director_can_prepare_drafts_and_cast_without_rendering_or_guessing(self):
        s = self.save_card(self.initial, "陆鸣", aliases=["男主"], look="白衫")
        s = self.save_card(s, "陆鸣", aliases=["男主"], look="青衫")
        s = self.save_card(s, "柳青", aliases=["女主角"], locked=False)
        s = self.save_card(s, "林宅", "scene", ["老宅"])
        request = dict(revision=s["revision"], action="男女主在老宅交锋")
        match = self.post("/assets/match", request)
        self.assertEqual(match["card_ids"], [s["assets"][-1]["id"]])
        self.assertIn("多个版本", match["notes"][0])
        self.assertIn("女主", match["notes"][1])
        self.assertEqual(self.client.get(self.path).json(), s)
        self.post("/assets/match", {**request, "revision": 1}, status=409)
        with patch("agents.director._suggest", side_effect=AssertionError("不允许文本调用")), \
             patch("harness.studio.generate_clip", side_effect=AssertionError("不允许视频调用")), \
             patch("harness.studio.generate_artwork", side_effect=AssertionError("不允许生图调用")):
            data = self.post("/chat", dict(revision=s["revision"], message="预览女主三视图"))
            self.assertEqual(data["design"]["card_id"], s["assets"][2]["id"])
            self.assertEqual(data["design"]["ratio"], "16:9")
            self.assertFalse(data["design"]["confirmation"])
            self.assertNotIn("plan", data)
            fail = self.post("/chat", dict(revision=data["project"]["revision"], message="生成男主三视图"))
            self.assertNotIn("design", fail)
            self.assertNotIn("plan", fail)
            answer = self.post("/chat", dict(revision=fail["project"]["revision"],
                message="把青衫男主和老宅连到直接视频，时长6秒"))
            self.assertEqual(answer["canvas"]["card_ids"], [s["assets"][i]["id"] for i in (1, 3)])
            self.assertEqual(answer["canvas"]["duration"], 6)
            self.assertEqual(answer["project"]["outputs"], s["outputs"])
            self.assertEqual(answer["project"]["assets"], s["assets"])
            self.assertNotIn("plan", answer)

    def test_canvas_script_pins_a_look_into_later_shot_design_and_frame_prompts(self):
        pixel = self.upload_test_image()
        s = self.save_card(self.initial, "林舟", aliases=["男主"], key=pixel, look="青衫")
        s = self.save_card(s, "林舟", aliases=["男主"], look="白衣")
        s = self.save_card(s, "明月", aliases=["女主"], key=pixel)
        s = self.save_card(s, "老宅", "scene", key=pixel)
        s = self.save_card(s, "路人", key=pixel)
        ids = [s["assets"][i]["id"] for i in (0, 2, 3)]
        plan = dict(revision=s["revision"], nodes=self.nodes[:3], settings=s["settings"],
                    source_assets=ids, instruction="男女主在老宅切磋")
        for invalid in (ids + [ids[0]], ids + [s["assets"][1]["id"]], ["a" * 32]):
            self.post("/preview", dict(plan, source_assets=invalid), status=422)
        self.post("/preview", dict(plan, nodes=self.nodes[:7]), status=422)
        preview = self.post("/preview", plan)
        self.assertEqual((preview["images"], preview["videos"]), (0, 0))
        self.post("/run", preview["plan"])
        written = self.wait_for_run()
        self.assertEqual(written["settings"], s["settings"])
        self.assertIn("明月", written["outputs"]["story_gen"])
        self.assertNotIn("路人", str(written["outputs"]))
        self.assertEqual(written["outputs"]["brief"]["source_assets"], ids)
        step = next(entry for entry in written["logs"] if entry["node"] == "story_gen")
        trace = self.client.get(self.path + "/trace/" + str(step["revision"])).json()
        self.assertEqual([a["id"] for a in trace["inputs"]["_assets"]], ids)
        self.assertNotIn("路人", str(trace["inputs"]))
        self.post("/run", dict(revision=written["revision"], settings=s["settings"], nodes=self.nodes[3:7]))
        result = self.wait_for_run()
        for row in result["asset_plan"]:
            self.assertEqual(row["status"], "ready", row)
        for shot in result["shot_design"]:
            self.assertEqual(shot["asset_ids"], ids)
        for frame in result["outputs"]["generate_ref_images"]:
            self.assertEqual([b["id"] for b in frame["bindings"]], ids)
            self.assertEqual(frame["generation_metadata"]["asset_reference_count"], 1)
            prompt = str(frame["generation_metadata"]["prompts"])
            self.assertIn("青衫", prompt)
            self.assertIn("三视图", prompt)
            self.assertIn("空间全景", prompt)
            self.assertNotIn("白衣", prompt)
            self.assertNotIn("路人", prompt)
        s = self.save_card(result, "林舟", id=s["assets"][1]["id"], look="白衣", aliases=["男主"],
                           match_mode="fixed", scene_indexes=[2])
        self.assertEqual(s["valid"]["generate_ref_images"], [1, 3])
        self.assertEqual(s["shot_design"][1]["asset_ids"][0], s["assets"][1]["id"])
        self.assertEqual(s["asset_plan"][0]["status"], "text")

    def test_ambiguous_alias_requires_choice_instead_of_using_an_arbitrary_image(self):
        state = self.save_card(self.initial, "林舟", aliases=["男主角"])
        state = self.save_card(state, "沈河", aliases=["男主"])
        s = self.post("/edit/story_gen", {"revision": state["revision"], "value": "男主角回到老宅。女主转身。庭院空无一人。"})
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=self.nodes[3:5]))
        s = self.wait_for_run()
        self.assertEqual(s["asset_plan"][0]["status"], "conflict")
        plan = dict(revision=s["revision"], settings=s["settings"], nodes=["asset_binding"])
        error = self.post("/preview", plan)
        self.assertIn("多张素材卡", str(error["errors"]))
        self.post("/run", plan, status=422)
        chosen = self.save_card(s, "林舟", id=s["assets"][0]["id"], aliases=["男主角"], match_mode="fixed", scene_indexes=[1])
        self.assertEqual(chosen["shot_design"][0]["asset_ids"], [s["assets"][0]["id"]])
        self.assertEqual(chosen["asset_plan"][0]["conflicts"], [])

    def test_director_keeps_named_outfit_and_missing_role_through_binding(self):
        pixel = self.upload_test_image()
        s = self.save_card(self.initial, "沈舟", aliases=["男主"], look="白衣")
        s = self.save_card(s, "沈舟", aliases=["男主"], key=pixel, look="青衫")
        s = self.save_card(s, "旧宅", "scene", ["老宅"])
        order = self.plan("青衫男主和女主在老宅切磋，做到素材绑定", s["revision"])
        self.post("/run", order["plan"])
        state = self.wait_for_run()
        self.assertEqual([r["name"] for r in state["outputs"]["key_elements"] if r["type"] == "role"],
                         ["沈舟", "女主"])
        for shot in state["outputs"]["asset_binding"]:
            self.assertEqual(shot["assets"][0]["look"], "青衫")
            self.assertEqual(shot["assets"][0]["references"][0]["key"], pixel)
            self.assertNotIn("白衣", str(shot))
        self.assertFalse(any(r["binding_issues"] for r in state["shot_design"]))

    def test_card_import_copies_only_selected_files_and_not_old_shot_numbers(self):
        pixel = self.upload_test_image()
        s = self.save_card(self.initial, "林舟", aliases=["男主"], key=pixel, match_mode="fixed", scene_indexes=[3])
        s = self.save_card(s, "旧房子", "scene", locked=False)
        other = self.client.post("/studio/projects", json={"title": "第二集"}).json()
        self.path = "/studio/projects/" + other["id"]
        order = dict(revision=0, source=s["id"], source_revision=s["revision"], card_ids=[s["assets"][0]["id"]])
        self.post("/assets/copy", dict(order, source_revision=1), status=409)
        self.post("/assets/copy", dict(order, card_ids=[s["assets"][1]["id"]]), status=422)
        copied = self.post("/assets/copy", order)
        card, = copied["assets"]
        self.assertNotEqual(card["id"], order["card_ids"][0])
        self.assertEqual(card["scene_indexes"], [])
        self.assertEqual((card["aliases"], card["match_mode"]), (["男主"], "auto"))
        self.assertEqual(self.client.get(self.path+"/images/"+pixel).status_code, 200)

    def tea_project(self):
        """Two shots of the same tea, then a cutaway. Only the source has a local image."""
        from tools.production import TOOLS

        elements = [
            dict(type="object", name="玻璃杯", description="空杯到满杯"),
            dict(type="object", name="茶叶", description="干茶最终完全展开"),
            dict(type="scene", name="茶园", description="晨雾"),
        ]
        shots = [
            dict(scene_index=1, element_ids=["object_1", "object_2"], description="玻璃杯与茶叶"),
            dict(scene_index=2, element_ids=["object_1", "object_2"], scene="暖白桌面",
                 description="玻璃杯冲茶", ai_visual_prompt="已经注满了一杯热茶",
                 first_frame_intent="水柱刚接触杯底", last_frame_intent="水位到达杯口",
                 motion_between_frames="注水并产生翻滚气泡", seedance_prompt="水柱继续注入"),
            dict(scene_index=3, element_ids=["scene_3"], description="茶园远景"),
        ]
        with patch.dict(TOOLS, key_elements=lambda _: elements, storyboard=lambda _: shots):
            self.post("/run", {"settings": {**self.initial["settings"], "user_request": "微距冲茶"},
                               "revision": 0, "nodes": self.nodes})
            state = self.wait_for_run()
        key = self.upload_test_image()
        imported = self.post("/frames", {"revision": state["revision"], "scene_index": 1, "first": key})
        self.post("/run", {"revision": imported["revision"], "nodes": self.nodes, "reuse_valid": True,
                           "settings": imported["settings"]})
        original = self.wait_for_run()
        request = dict(revision=original["revision"], source_scene=1, frame="first", scene_indexes=[2],
                       subjects=[
                           dict(element_id="object_1", description="薄壁平底直筒", variations="液面高度"),
                           dict(element_id="object_2", description="一片叶，主脉分叉", variations="叶片卷曲度"),
                       ])
        return original, request, key

    def test_continuity_shares_one_frame_across_two_subjects_and_limits_rerender(self):
        original, request, key = self.tea_project()
        self.assertTrue(any("未与其他镜头共用基准图" in w for w in original["review"]["warnings"]))
        locked = self.post("/lock", {"revision": original["revision"], "scene_index": 1,
                                     "node": "generate_ref_images", "locked": True})
        updated = self.post("/continuity", {**request, "revision": locked["revision"]})
        self.assertEqual(updated["revision"], locked["revision"] + 1)
        self.assertEqual(updated["outputs"], original["outputs"])
        self.assertEqual(updated["logs"], original["logs"])
        self.assertEqual(updated["locks"]["generate_ref_images"], [1])
        self.assertEqual([card["name"] for card in updated["assets"]], ["玻璃杯", "茶叶"])
        for card in updated["assets"]:
            self.assertTrue(card["locked"])
            self.assertEqual(card["scene_indexes"], [2])
            self.assertEqual(card["references"], [{"key": key, "view": "第 1 镜首帧"}])
        for node in ("asset_binding", "generate_ref_images", "video_generation", "quality_check"):
            self.assertEqual(original["valid"][node], [1, 2, 3])
            self.assertEqual(updated["valid"][node], [1, 3])
        self.assertEqual(updated["valid"]["voiceover"], [1, 2, 3])
        self.assertEqual(updated["status"]["timeline"], "stale")
        self.assertFalse(any("未与其他镜头共用基准图" in w for w in updated["review"]["warnings"]))

        preview = self.plan("只给第2镜生成参考帧，不生成视频", updated["revision"])
        self.assertEqual(preview["scopes"], {"asset_binding": [2], "generate_ref_images": [2]})
        self.assertEqual((preview["images"], preview["videos"]), (1, 0))
        self.assertEqual(preview["frame_plan"]["2"]["reference_count"], 1)
        self.assertEqual(preview["frame_plan"]["2"]["continuity_gaps"], [])
        self.post("/run", preview["plan"])
        finished = self.wait_for_run()
        frames = finished["outputs"]["generate_ref_images"]
        for i in (0, 2):
            self.assertEqual(frames[i], original["outputs"]["generate_ref_images"][i])
        self.assertTrue(frames[1]["first_frame_url"].startswith("mock://"))
        self.assertEqual(frames[1]["reference_urls"].count("studio-reference://" + key), 1)
        self.assertEqual(frames[1]["generation_metadata"]["asset_reference_count"], 1)
        prompt = frames[1]["generation_metadata"]["prompts"]["first_frame"]
        self.assertRegex(prompt, "参考图1：.*玻璃杯.*茶叶")
        self.assertNotIn("参考图2", prompt)
        self.assertIn("水柱刚接触杯底", prompt)
        self.assertIn("暖白桌面", prompt)
        for later in ("水位到达杯口", "注水并产生翻滚气泡", "已经注满了一杯热茶", "空杯到满杯", "干茶最终完全展开"):
            self.assertNotIn(later, prompt)

        self.post("/run", {"nodes": ["video_generation"], "revision": finished["revision"],
                           "settings": finished["settings"]})
        result = self.wait_for_run()
        videos = result["outputs"]["video_generation"]
        self.assertTrue(all(row["video_url"].startswith("mock://") for row in videos))
        self.assertIn("水柱继续注入", videos[1]["description"])
        for subject in request["subjects"]:
            for detail in (subject["description"], subject["variations"]):
                self.assertIn(detail, prompt)
                self.assertIn(detail, videos[1]["description"])
                for i in (0, 2):
                    self.assertNotIn(detail, videos[i]["description"])
        self.assertEqual(result["outputs"]["storyboard"], original["outputs"]["storyboard"])

    def test_continuity_scopes_each_subject_to_visible_shots_and_separates_pair_states(self):
        original, request, _ = self.tea_project()
        shots = original["outputs"]["storyboard"]
        shots[2].update(description="茶园旁空杯特写", element_ids=["object_1", "scene_3"])
        edited = self.post("/edit/storyboard", {"revision": original["revision"], "value": shots})
        saved = self.post("/continuity", {**request, "revision": edited["revision"], "scene_indexes": [2, 3]})
        self.assertEqual({a["name"]: a["scene_indexes"] for a in saved["assets"]},
                         {"玻璃杯": [2, 3], "茶叶": [2]})
        self.post("/continuity", {**request, "revision": saved["revision"]}, status=422)
        self.assertEqual(self.client.get(self.path).json(), saved)
        preview = self.plan("只给第2镜制作首尾帧，不生成视频", saved["revision"])
        self.assertEqual((preview["images"], preview["videos"]), (2, 0))
        self.assertEqual(preview["frame_plan"]["2"]["reference_count"], 1)
        self.post("/run", preview["plan"])
        result = self.wait_for_run()
        prompts = result["outputs"]["generate_ref_images"][1]["generation_metadata"]["prompts"]
        start, end = "水柱刚接触杯底", "水位到达杯口"
        self.assertIn(start, prompts["first_frame"])
        self.assertNotIn(end, prompts["first_frame"])
        self.assertIn(end, prompts["last_frame"])
        self.assertNotIn(start, prompts["last_frame"])
        self.assertRegex(prompts["last_frame"], "参考图2：.*玻璃杯.*茶叶")
        self.assertIn("注水并产生翻滚气泡", prompts["frame_pair"])
        for name in ("first_frame", "last_frame"):
            self.assertNotIn("注水并产生翻滚气泡", prompts[name])
            self.assertNotIn("已经注满了一杯热茶", prompts[name])

    def test_continuity_rejects_invalid_requests_without_partial_cards_or_invalidation(self):
        original, request, _ = self.tea_project()
        cup, leaf = request["subjects"]
        for change in (
            {"scene_indexes": [1, 2]}, {"scene_indexes": [2, 3]}, {"scene_indexes": [4]},
            {"frame": "last"}, {"source_scene": 2, "scene_indexes": [1]},
            {"subjects": [cup, cup]}, {"subjects": [cup, {**leaf, "element_id": "scene_3"}]},
            {"subjects": [cup, {**leaf, "element_id": "missing"}]}, {"key": "arbitrary.png"},
        ):
            with self.subTest(change=change):
                self.post("/continuity", {**request, **change}, status=422)
                self.assertEqual(self.client.get(self.path).json(), original)
        locked = self.post("/lock", {"revision": original["revision"], "scene_index": 2,
                                     "node": "video_generation", "locked": True})
        self.post("/continuity", request, status=409)
        self.post("/continuity", {**request, "revision": locked["revision"]}, status=422)
        self.assertEqual(self.client.get(self.path).json(), locked)
        shots = locked["outputs"]["storyboard"]
        shots[0]["first_frame_intent"] = "更换机位"
        edited = self.post("/edit/storyboard", {"revision": locked["revision"], "value": shots})
        self.assertNotIn(1, edited["valid"]["generate_ref_images"])
        error = self.post("/continuity", {**request, "revision": edited["revision"]}, status=422)
        self.assertIn("有效的参考帧", error["detail"])
        self.assertEqual(self.client.get(self.path).json(), edited)

    def test_locked_role_version_only_invalidates_assigned_shots(self):
        key = self.upload_test_image()
        card = {"kind":"role", "name":"小林", "look":"蓝衫", "description":"黑发", "locked": True,
                "scene_indexes":[2], "references":[{"key":key,"view":"正面"}]}
        saved = self.post("/assets", {"revision":0, "card":card})
        self.post("/run", self.plan("自动完成整片", saved["revision"])["plan"])
        original = self.wait_for_run()
        frames = original["outputs"]["generate_ref_images"]
        self.assertIn("studio-reference://"+key, frames[1]["reference_urls"])
        self.assertNotIn("studio-reference://"+key, frames[0]["reference_urls"])
        self.assertEqual(frames[1]["bindings"][0]["name"], "小林")
        self.post("/assets", {"revision":original["revision"], "card":{**card,"look":"红衫"}}, status=422)
        next_card = {**card,"id":saved["assets"][0]["id"],"look":"红衫"}
        new = self.post("/assets", {"revision":original["revision"],"card":next_card})
        self.assertEqual(new["assets"][0]["version"], 2)
        self.assertNotEqual(new["assets"][0]["look_id"], original["assets"][0]["look_id"])
        self.assertEqual(new["assets"][0]["character_id"], original["assets"][0]["character_id"])
        for node in ("asset_binding","video_generation","generate_ref_images","quality_check"):
            self.assertEqual(new["valid"][node], [1,3])
        self.assertEqual(new["valid"]["subtitles"],[1,2,3])
        self.assertEqual(self.client.post(self.path+"/images", files={"file":("bad.png",b"bad")}).status_code,422)
        project = self.client.post("/studio/projects",json={"title":"另一个项目"}).json()
        self.assertEqual(self.client.get("/studio/projects/"+project["id"]+"/images/"+key).status_code,404)

    def test_lock_is_enforced_by_preview_run_and_manual_edit(self):
        self.post("/run",self.plan("执行全流程")["plan"])
        original = self.wait_for_run()
        state = self.post("/lock", {"revision":original["revision"], "scene_index":2, "node":"video_generation","locked":True})
        plan = {"revision":state["revision"],"settings":state["settings"],"nodes":["video_generation"],"scene_indexes":[2]}
        for action in ("/preview","/run"):
            self.post(action,plan,status=422)
        board = state["outputs"]["storyboard"]
        board[1]["description"] = "重新构图"
        self.post("/edit/storyboard", {"revision":state["revision"],"value":board},status=422)
        board[1]["description"] = original["outputs"]["storyboard"][1]["description"]
        board[1]["dialogue_or_voiceover"] = "旁白仍然允许修改"
        state = self.post("/edit/storyboard", {"revision":state["revision"],"value":board})
        self.assertEqual(state["valid"]["video_generation"],[1,2,3])
        self.assertEqual(state["locks"]["video_generation"],[2])
        released = self.post("/lock", {"revision":state["revision"], "scene_index":2, "node":"video_generation","locked":False})
        self.post("/run",{**plan,"revision":released["revision"]})
        self.assertEqual(self.wait_for_run()["status"]["video_generation"], "success")

    def test_footage_can_skip_all_generation_and_export_only_with_real_sources(self):
        from types import SimpleNamespace
        self.post("/run",self.plan("先设计3个分镜，先不出图")["plan"])
        state = self.wait_for_run()
        with patch("services.project_media.inspect_clip",return_value=SimpleNamespace(
            width=1280,height=720,duration=7.5,has_audio=False)):
            for i in (1,2,3):
                url = f"{self.path}/footage/{i}?revision={state['revision']}&offset=1.5"
                response = self.client.post(url,files={"file":("sample.mp4",b"FAKE_LOCAL_FILE")})
                self.assertEqual(response.status_code,200,response.text)
                state = response.json()
        self.assertNotIn("generate_ref_images",state["outputs"])
        plan = dict(revision=state["revision"],settings=state["settings"],reuse_valid=True,
                    export_mode="source",nodes=["quality_check","voiceover","subtitles","timeline","video_integration","asset_management"])
        def stand_in(clips, target, **kwargs):
            self.assertEqual(len(clips),3)
            self.assertEqual(kwargs["cuts"],[(1.5,5)]*3)
            self.assertEqual(kwargs["ratio"],"9:16")
            target.write_bytes(b"FAKE_OUTPUT")
            return {"duration_seconds":15, "subtitle_path":None}
        with patch("tools.production.check_clip", checked_fixture), patch(
                "services.project_media.render_local", side_effect=stand_in) as render:
            self.post("/run",plan)
            final = self.wait_for_run()
            render.assert_called_once()
        self.assertFalse(final["outputs"]["asset_management"]["simulated"])
        key = final["outputs"]["video_integration"]["video_key"]
        self.assertEqual(self.client.get(self.path+"/media/"+key).content,b"FAKE_OUTPUT")

    def test_export_is_rejected_for_mock_footage(self):
        self.post("/run",self.plan("自动完成整片")["plan"])
        state = self.wait_for_run()
        request = dict(revision=state["revision"],settings=state["settings"],export_mode="source",nodes=["video_integration"])
        self.assertTrue(self.post("/preview",request)["errors"])
        self.post("/run",request,status=422)

    def upload_music(self, state, name, data, status=200):
        with patch("services.project_media.inspect_music", return_value=1.5):
            response = self.client.post(f"{self.path}/music?revision={state['revision']}",
                                        files={"file": (name, data)})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_music_mock_pipeline_has_no_narration_and_mode_changes_keep_visual_results(self):
        settings = dict(self.initial["settings"], audio_mode="music", voiceover=False)
        project = self.post("/settings", {"revision": 0, "settings": settings})
        plan = self.plan("自动完成整片", project["revision"])["plan"]
        self.assertEqual(plan["settings"]["audio_mode"], "music")
        with patch("tools.production.voice_tracks") as synthesize:
            self.post("/run", plan)
            state = self.wait_for_run()
            synthesize.assert_not_called()
        self.assertTrue(state["outputs"]["video_integration"]["simulated"])
        self.assertTrue(all(not r["dialogue_or_voiceover"] and not r["sfx"] for r in state["outputs"]["storyboard"]))
        self.assertIn("导入背景音乐", state["review"]["advice"])
        self.assertTrue(all(not r["audio_url"] and not r["text"] for r in state["outputs"]["voiceover"]))
        self.assertTrue(all(not r["audio"] and not r["narration"] for r in state["outputs"]["timeline"]))
        self.post("/preview", dict(revision=state["revision"], settings=settings, nodes=["voiceover"],
                                   local_speech=True), status=422)
        self.post("/settings", dict(revision=state["revision"], settings=dict(settings, voiceover=True)), status=422)
        # Both modes disable narration. The mode change still requires a fresh mix.
        changed = self.post("/settings", dict(revision=state["revision"], settings=dict(settings, audio_mode="silent")))
        for node in ("storyboard", "asset_binding", "generate_ref_images", "video_generation", "quality_check"):
            self.assertEqual(changed["outputs"][node], state["outputs"][node])
            self.assertEqual(changed["status"][node], "success")
        for node in ("timeline", "video_integration", "asset_management"):
            self.assertEqual(changed["status"][node], "stale")
        self.upload_music(changed, "素材.wav", b"audio", status=422)

    def test_music_upload_is_project_scoped_versioned_and_cannot_be_forged(self):
        self.upload_music(self.initial, "素材.wav", b"audio", status=422)
        settings = dict(self.initial["settings"], audio_mode="music", voiceover=False)
        project = self.post("/settings", dict(revision=0, settings=settings))
        self.upload_music(project, "素材.mp4", b"video", status=422)
        first = self.upload_music(project, "晨曲.WAV", b"first")
        key = first["settings"]["music_key"]
        self.assertTrue(key.endswith(".wav"))
        self.assertEqual(first["settings"]["music_name"], "晨曲.WAV")
        self.assertEqual(self.client.get(self.path + "/music/" + key).content, b"first")
        self.upload_music(project, "旧版本.wav", b"stale", status=409)
        self.assertEqual(self.client.get(self.path).json()["revision"], first["revision"])
        other = self.client.post("/studio/projects", json={"title": "另一个项目", "settings": settings}).json()
        other_path = "/studio/projects/" + other["id"]
        self.assertEqual(self.client.get(other_path + "/music/" + key).status_code, 404)
        self.assertEqual(self.client.post(other_path + "/settings",
                                         json={"revision": 0, "settings": first["settings"]}).status_code, 422)
        self.assertEqual(self.client.post("/studio/projects",
                                         json={"title": "越权绑定", "settings": first["settings"]}).status_code, 422)
        self.post("/preview", dict(revision=first["revision"], nodes=["brief"],
                                   settings=dict(first["settings"], music_key="a" * 64 + ".mp3")), status=422)
        replaced = self.upload_music(first, "夜曲.mp3", b"second")
        new_key = replaced["settings"]["music_key"]
        self.assertNotEqual(key, new_key)
        self.assertEqual(self.client.get(self.path + "/music/" + new_key).content, b"second")
        restored = self.post(f"/restore/{first['revision']}", {"revision": replaced["revision"]})
        self.assertEqual(restored["settings"]["music_key"], key)
        self.assertEqual(self.client.get(self.path + "/music/" + key).content, b"first")

    def test_music_export_requires_upload_and_replacement_invalidates_only_delivery(self):
        from types import SimpleNamespace

        settings = dict(self.initial["settings"], scene_count=1, duration_seconds=5, audio_mode="music", voiceover=False)
        self.post("/run", dict(revision=0, settings=settings, nodes=self.nodes))
        state = self.wait_for_run()
        with patch("services.project_media.inspect_clip", return_value=SimpleNamespace(
                width=720, height=1280, duration=5, has_audio=True)):
            response = self.client.post(f"{self.path}/footage/1?revision={state['revision']}",
                                        files={"file": ("原片.mp4", b"local clip")})
        self.assertEqual(response.status_code, 200, response.text)
        local = response.json()
        plan = dict(revision=local["revision"], settings=local["settings"], reuse_valid=True, export_mode="music",
                    nodes=["quality_check", "voiceover", "subtitles", "timeline", "video_integration", "asset_management"])
        missing, = self.post("/preview", plan)["errors"]
        self.assertIn("背景音乐", missing)
        self.post("/run", plan, status=422)
        uploaded = self.upload_music(local, "音乐.m4a", b"chosen track")
        plan = self.plan("用本地片段剪辑并导出 MP4", uploaded["revision"])["plan"]
        self.assertEqual(plan["export_mode"], "music")
        self.assertEqual(plan["settings"]["music_key"], uploaded["settings"]["music_key"])
        self.assertFalse(self.post("/preview", plan)["errors"])
        self.assertTrue(self.post("/preview", dict(plan, export_mode="source"))["errors"])

        def render(clips, target, **kwargs):
            self.assertEqual(kwargs["audio"].read_bytes(), b"chosen track")
            self.assertTrue(kwargs["loop_audio"])
            self.assertFalse(kwargs["silent"])
            target.write_bytes(b"local output")
            return {"duration_seconds": 5}

        with patch("tools.production.check_clip", checked_fixture), patch(
                "services.project_media.render_local", side_effect=render) as renderer:
            self.post("/run", plan)
            exported = self.wait_for_run()
            renderer.assert_called_once()
        self.assertFalse(exported["outputs"]["video_integration"]["simulated"])
        changed = self.upload_music(exported, "另一首.wav", b"new track")
        for node in ("video_generation", "quality_check", "voiceover", "subtitles", "timeline"):
            self.assertEqual(changed["outputs"][node], exported["outputs"][node])
            self.assertEqual(changed["status"][node], "success")
        self.assertEqual(changed["status"]["video_integration"], "stale")
        self.assertEqual(changed["status"]["asset_management"], "stale")
        self.post("/run", plan, status=409)
        silent = self.post("/settings", dict(revision=changed["revision"],
                                             settings=dict(changed["settings"], audio_mode="silent")))
        estimate = self.plan("用本地片段剪辑并导出 MP4", silent["revision"])
        self.assertEqual(estimate["plan"]["export_mode"], "silent")
        self.assertNotIn("video_generation", estimate["scopes"])

    def test_mixed_imported_and_missing_footage_reuses_only_needed_branches(self):
        from types import SimpleNamespace

        self.post("/run", self.plan("先做分镜")["plan"])
        state = self.wait_for_run()
        with patch("services.project_media.inspect_clip", return_value=SimpleNamespace(
                width=1280, height=720, duration=8, has_audio=True)):
            response = self.client.post(f"{self.path}/footage/2?revision={state['revision']}",
                                        files={"file": ("original.mp4", b"LOCAL")})
            self.assertEqual(response.status_code, 200, response.text)
            state = response.json()
        imported = state["outputs"]["video_generation"][0]
        locked = self.post("/lock", {"node": "video_generation", "scene_index": 2,
                                    "locked": True, "revision": state["revision"]})
        estimate = self.plan("自动完成整片", locked["revision"])
        for key in ("asset_binding", "generate_ref_images", "video_generation"):
            self.assertEqual(estimate["scopes"][key], [1, 3])
        self.post("/run", estimate["plan"])
        result = self.wait_for_run()
        self.assertEqual(result["outputs"]["video_generation"][1], imported)
        self.assertEqual(result["status"]["timeline"], "success")
        message = self.post("/chat", {"revision": result["revision"], "message": "用本地片段剪辑并导出 MP4"})
        self.assertIn("还缺第 1、3 镜", message["project"]["history"][-1]["content"])

    def test_trace_snapshot_is_scoped_and_survives_later_updates(self):
        self.enterContext(patch("services.project_media.synthesize_narration", side_effect=speech_fixture))
        self.post("/run", self.plan("先给第2镜配音")["plan"])
        state = self.wait_for_run()
        entry = state["logs"][-1]
        url = self.path + "/trace/" + str(entry["revision"])
        before = self.client.get(url).json()
        self.assertEqual(before["entry"]["node"], "voiceover")
        self.assertEqual(before["entry"]["scope"], [2])
        self.assertEqual(len(before["inputs"]["storyboard"]), 1)
        self.assertIsNone(before["before"])
        self.post("/run", self.plan("只重配第二镜的旁白", state["revision"])["plan"])
        after = self.wait_for_run()
        self.assertEqual(self.client.get(url).json(), before)
        latest = self.client.get(self.path + "/trace/" + str(after["logs"][-1]["revision"])).json()
        self.assertEqual(latest["before"], before["after"])
        self.assertNotEqual(latest["before"], latest["after"])
        self.assertEqual(self.client.get(self.path + "/versions/" + str(state["revision"])).json(), state)
        self.assertEqual(self.client.get(self.path + "/trace/0").status_code, 404)

    def test_paid_media_policy_rejects_dispatch_before_any_provider_call(self):
        from graphs.studio import Plan
        from services.studio_generation import verify_preview

        estimate = self.plan("先给第2镜制作首尾帧")
        image_plan = {**estimate["plan"], "real_images": True}
        disabled = self.post("/preview", image_plan)
        self.assertTrue(disabled["errors"])
        self.assertFalse(disabled["confirmation"])
        self.post("/run", image_plan, status=422)
        with patch("services.studio_generation.media_capabilities", return_value={"images": 2, "videos": 1}):
            allowed = self.post("/preview", image_plan)
            self.assertEqual(allowed["errors"], [])
            self.assertTrue(allowed["confirmation"])
            self.assertTrue(allowed["real_media"])
            # Only validate the proof. Do not dispatch a chargeable plan.
            verify_preview(self.initial["id"], Plan.model_validate(allowed["plan"]), allowed["confirmation"])
            self.post("/run", image_plan, status=422)
            altered = self.client.post(self.path + "/run", json={**image_plan, "scene_indexes": [1]},
                                       headers={"X-Studio-Confirm": allowed["confirmation"]})
            self.assertEqual(altered.status_code, 422)
            self.assertTrue(self.post("/preview", {**image_plan, "scene_indexes": []})["errors"])
            video = self.post("/preview", {**estimate["plan"], "nodes": self.nodes[:8], "real_video": True})
            self.assertIn("实际参考帧", " ".join(video["errors"]))
            self.assertFalse(video["confirmation"])
            full = self.post("/preview", {"revision": 0, "nodes": self.nodes,
                                          "settings": {**estimate["plan"]["settings"], "scene_count": 1, "duration_seconds": 5,
                                                       "frame_overrides": {}, "frame_mode": "first_last_frame"},
                                          "real_images": True, "real_video": True, "export_mode": "narration"})
            self.assertEqual(full["errors"], [])
            self.assertEqual((full["images"], full["videos"]), (2,1))
            self.assertTrue(full["confirmation"])
        self.assertEqual(self.client.get(self.path).json()["revision"], 0)

    def test_failure_keeps_completed_parallel_work_for_resume(self):
        from tools.production import TOOLS

        with patch.dict(TOOLS, {"asset_binding": lambda task: (_ for _ in ()).throw(ValueError("素材暂不可用"))}):
            self.post("/run", self.plan("全流程")["plan"])
            state = self.wait_for_run("failed")
        self.assertEqual(state["run"]["active"], ["asset_binding"])
        self.assertEqual(state["status"]["voiceover"], "success")
        self.assertNotIn("voiceover", state["run"]["pending"])
        failure = next(entry for entry in state["logs"] if entry["status"] == "failed")
        self.assertIsNone(self.client.get(self.path + "/trace/" + str(failure["revision"])).json()["after"])
        self.post("/resume", {"revision": state["revision"]})
        result = self.wait_for_run()
        self.assertEqual(result["outputs"]["voiceover"], state["outputs"]["voiceover"])

    def test_missing_dependencies_block_preview_and_dispatch(self):
        plan = {"nodes": ["video_generation"], "settings": self.initial["settings"], "revision": 0}
        preview = self.post("/preview", plan)
        self.assertTrue(preview["errors"])
        self.post("/run", plan, status=422)
        state = self.client.get(self.path).json()
        self.assertEqual(state["revision"], 0)
        self.assertEqual(state["outputs"], {})

    def test_import_story_and_run_only_dependent_steps(self):
        imported = self.post("/edit/story_gen", {"revision": 0, "value": "月升时，江岸的路灯亮了。渡船靠岸。旅客挥手告别。"})
        self.post("/run", {"revision": imported["revision"], "settings": imported["settings"],
                           "nodes": ["storyboard", "key_elements"]})
        state = self.wait_for_run()
        self.assertEqual(set(state["outputs"]), {"story_gen", "key_elements", "storyboard"})
        self.assertEqual(len(state["outputs"]["storyboard"]), 3)
        self.assertIn("渡船靠岸", state["outputs"]["storyboard"][1]["description"])
        self.assertEqual("旅客挥手告别。", state["outputs"]["storyboard"][2]["dialogue_or_voiceover"])

    def test_manual_narration_change_only_invalidates_the_audio_branch(self):
        self.post("/run", self.plan("执行全流程")["plan"])
        state = self.wait_for_run()
        shots = state["outputs"]["storyboard"]
        shots[1]["dialogue_or_voiceover"] = "月色真好。"
        new = self.post("/edit/storyboard", {"revision": state["revision"], "value": shots})
        self.assertEqual(new["valid"]["voiceover"], [1, 3])
        self.assertEqual(new["valid"]["subtitles"], [1, 3])
        self.assertEqual(new["status"]["timeline"], "stale")
        self.assertEqual(new["status"]["quality_check"], "success")
        self.assertEqual(new["outputs"]["video_generation"], state["outputs"]["video_generation"])

    def test_text_model_flow_with_in_memory_responses_and_single_shot_revision(self):
        import json
        from services.llm_types import LLMRawResult
        from settings import AppSettings

        requests = []
        responses = {
            "director": {"nodes": ["storyboard"]},
            "studio_brief": {"concept": "归航", "hook": "晨雾中的小船", "visual_style": "灰蓝",
                             "sound_design": "汽笛", "ending": "靠岸"},
            "outline": "开场、小船、码头。",
            "story": "江面晨雾弥漫，小船缓缓靠岸。",
            "elements": [{"type": "object", "name": "小船"}],
            "storyboard": [{"scene_index": i+1, "duration": seconds, "description": text}
                           for i,(seconds,text) in enumerate(zip([4,5,6], ["江面", "小船", "码头"]))],
            "studio_review": {"accepted": True, "feedback": "分镜符合叙事逻辑"},
            "studio_revise": [{"scene_index": 2, "description": "船身细节", "duration": 9}],
        }

        def fake(**kwargs):
            purpose = kwargs["purpose"]
            requests.append(purpose)
            response = responses[purpose]
            return LLMRawResult(text=response if isinstance(response,str) else json.dumps(response,ensure_ascii=False),
                                provider="mock", model="fixture")
        with (patch("api.studio._llm_enabled", return_value=True),
              patch("services.llm.get_settings", return_value=AppSettings()),
              patch("services.llm.LLMService.invoke_raw", side_effect=fake)):
            preview = self.post("/chat", {"message": "先设计3个分镜", "revision": 0, "use_llm": True})
            self.post("/run", preview["plan"])
            state = self.wait_for_run()
            self.assertEqual([r["duration"] for r in state["outputs"]["storyboard"]], [4,5,6])
            self.assertEqual(requests,["director","studio_brief","outline","story","elements","storyboard","studio_review"])
            self.post("/run", {"nodes": ["storyboard"], "use_llm": True, "scene_indexes": [2],
                               "settings": state["settings"], "revision": state["revision"], "instruction": "靠近船身"})
            updated = self.wait_for_run()
        self.assertEqual(requests[-2:], ["studio_revise","studio_review"])
        shots = updated["outputs"]["storyboard"]
        self.assertEqual([s["description"] for s in shots], ["江面", "船身细节", "码头"])
        self.assertEqual([s["duration"] for s in shots], [4,5,6])


if __name__ == "__main__":
    unittest.main()
