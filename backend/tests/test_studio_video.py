"""Offline checks for video pricing, confirmation, per-shot dispatch and take selection."""
from __future__ import annotations

import base64
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.director import plan_message
from graphs.studio import DEPS, Plan, Settings
from harness.studio import Harness
from services.media import MediaService
from services.media_policy import media_session
from services.seedance import FAST, MINI, STANDARD, VideoChoice, VideoDefaults
from services.studio_assets import save_image
from services.studio_models import Preferences, rack
from services.studio_store import StudioStore
from services.studio_vault import StudioVault
from services.video_cost import budget_issue, quote
from settings import AppSettings, get_settings

PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII=")
BASIC = dict(model=MINI, resolution="480p")
FINE = dict(model=STANDARD, resolution="1080p")
QUICK = dict(model=FAST, resolution="720p")


class VideoPlanningTests(unittest.TestCase):
    def test_default_and_configured_standalone_requests(self):
        with patch("settings._load_env_files"), patch.dict(os.environ, {}, clear=True):
            config = get_settings.__wrapped__()
            self.assertEqual((config.video.model, config.video.resolution), (MINI, "480p"))
            os.environ.update(VIDEO_MODEL=FAST, VIDEO_RESOLUTION="720p", VIDEO_CALLBACK_URL="https://example.invalid/cb")
            config = get_settings.__wrapped__()
        with patch("services.media.get_settings", return_value=config):
            service = MediaService()
            data = service._build_seedance_payload(content=[], duration=4)
            self.assertEqual((data["model"], data["resolution"]), (FAST, "720p"))
            self.assertEqual(data["callback_url"], "https://example.invalid/cb")
            self.assertTrue(data["return_last_frame"])
            self.assertNotIn("camera_fixed", data)
            self.assertNotIn("service_tier", data)
            self.assertEqual(service._build_seedance_payload(content=[], duration=-1)["duration"], -1)
            service.video_settings.resolution = "1080p"
            with self.assertRaisesRegex(ValueError, "不支持"):
                service._build_seedance_payload(content=[], duration=5)

    def test_official_prices_and_supported_dimensions(self):
        for model, rates in [(MINI, [116, 248]), (FAST, [186, 400]), (STANDARD, [231, 497, 1239, 2527])]:
            for res, price in zip(("480p", "720p", "1080p", "4k"), rates):
                with self.subTest(model=model, res=res):
                    self.assertEqual(quote(model, res, "16:9", 5)["estimated_fen"], price)
                    self.assertEqual(quote(model, res, "9:16", 5)["estimated_fen"], price)
        self.assertEqual(quote(MINI, "480p", "9:16", 5)["size"], "496×864")
        self.assertEqual(quote(MINI, "720p", "1:1", 5)["size"], "960×960")
        self.assertEqual(quote(STANDARD, "4k", "1:1", 15)["size"], "2880×2880")
        self.assertIsNone(quote("custom-id", "480p", "16:9", 5)["estimated_fen"])
        self.assertIsNone(quote(MINI, "480p", "16:9", 3)["estimated_fen"])
        self.assertTrue(budget_issue(None, 100))
        self.assertFalse(budget_issue(None, None))
        self.assertFalse(budget_issue(116, 116))
        self.assertTrue(budget_issue(116, 115))

    def test_bad_combinations_rejected_before_provider(self):
        for model in (MINI, FAST):
            for res in ("1080p", "4k", "8k"):
                with self.assertRaises(ValidationError):
                    VideoChoice(model=model, resolution=res)
                with self.assertRaises(ValidationError):
                    Preferences(video_model=model, video_resolution=res)
        with self.assertRaises(ValidationError):
            Settings(video_overrides={4: BASIC})
        with self.assertRaises(ValidationError):
            Plan(revision=0, settings=Settings(), nodes=["video_generation"], scene_indexes=[2], video_choices={1: BASIC})
        with self.assertRaises(ValidationError):
            VideoChoice(model="not-a-configured-endpoint", resolution="480p")
        with self.assertRaises(ValidationError):
            Preferences(video_budget_fen=0)

    def test_director_prices_and_explicit_retake_are_local(self):
        context = dict(**Settings().model_dump(), completed=["storyboard"],
                       storyboard=[dict(scene_index=i, title=str(i), duration=5) for i in [1, 2, 3]])
        with patch("agents.director._suggest", side_effect=AssertionError("external planning")):
            result = plan_message("帮我计算这部小说短剧生成一分钟需要多少钱", context, use_llm=True)
            self.assertFalse(result["nodes"])
            self.assertIn("60 秒", result["reply"])
            self.assertIn("Mini", result["reply"])
            self.assertIn("720p", plan_message("不要生成视频，只想比较480p和720p的价格", context)["reply"])
            for msg, ids, choice in [
                ("使用最便宜的模型，先给第1镜生成一个测试视频", [1], BASIC),
                ("只把第1、3镜重新生成1080p", [1, 3], FINE),
                ("用 Fast 720p 给第二镜生成视频", [2], QUICK),
                ("第2镜效果不好，换标准版试一下，保留原视频", [2], dict(model=STANDARD, resolution="720p")),
            ]:
                plan = plan_message(msg, context, use_llm=True)
                self.assertEqual(plan["nodes"], ["video_generation"])
                self.assertEqual((plan["scene_indexes"], plan["video_choice"]), (ids, choice))
                self.assertFalse(plan.get("real_video"))
            skip = plan_message("全部使用Mini 480p，已经完成的不要再生成", context)
            self.assertTrue(skip["keep_existing_video"] and skip["reuse_valid"])
            bad = plan_message("用 Mini 生成 4K 视频", context)
            self.assertEqual(bad["nodes"], [])
            self.assertIn("720p", bad["reply"])
            self.assertFalse(plan_message("不要生成视频，Mini 480p", context)["nodes"])
        self.assertEqual(plan_message("全流程用 Fast 720p", context)["video_choice"], QUICK)

    def test_director_budget_prioritizes_closeup_without_raising_cap(self):
        context = dict(**Settings().model_dump(), completed=["storyboard"],
                       storyboard=[dict(scene_index=i, shot_type="特写" if i == 2 else "远景", duration=5)
                                   for i in [1, 2, 3]], _video_defaults=VideoDefaults(budget_fen=480))
        plan = plan_message("整个视频预算控制在50元以内，重点保证特写和产品展示镜头的质量", context)
        self.assertEqual(plan["video_budget_fen"], 5000)
        self.assertEqual(plan["video_choices"][2]["resolution"], "720p")
        self.assertEqual(plan["video_choices"][1], BASIC)
        self.assertEqual(plan["video_choices"][3], BASIC)

    def test_mixed_queries_use_the_requested_shots_and_preserve_saved_models(self):
        settings = Settings(video_config=BASIC, video_overrides={2: QUICK})
        context = dict(**settings.model_dump(mode="json"), completed=["storyboard"],
                       storyboard=[dict(scene_index=i, title=str(i), duration=5) for i in [1, 2, 3]])
        with patch("agents.director._suggest", side_effect=AssertionError("external planning")):
            for text, cost in (
                ("全片用 Mini 480p，第2镜用标准版 1080p，多少钱？", "14.71"),
                ("第1镜用 Mini 480p，第2镜用 Fast 720p 需要多少钱", "5.16"),
                ("第2镜用 Fast 720p，其余用 Mini 480p，只看报价", "6.32"),
                ("按当前设置估算全片视频多少钱", "6.32"),
                ("只把第2镜降到480p，多少钱", "1.86"),
            ):
                response = plan_message(text, context, use_llm=True)
                self.assertEqual(response["nodes"], [])
                self.assertEqual(response["changes"], [])
                self.assertIn("合计约 ¥" + cost, response["reply"])
            small = dict(model=FAST, resolution="480p")
            proposal = plan_message("只把第2镜清晰度降到480p，镜头轻轻推进", context, use_llm=True)
            self.assertEqual(proposal["video_choice"], small)
            self.assertEqual(proposal["instruction"], "镜头轻轻推进")
            self.assertEqual(proposal["scene_indexes"], [2])
            self.assertEqual(proposal["nodes"], ["video_generation"])
            batch = plan_message("把第1、2镜的清晰度改成480p", context, use_llm=True)
            self.assertEqual(batch["video_choices"], {2: small})
            self.assertEqual(batch["video_choice"], BASIC)
            full = plan_message("全流程用 Mini 480p，第2镜用 Fast 720p", context)
            self.assertEqual(full["scene_indexes"], [])
            self.assertEqual(full["video_choices"], {2: QUICK})
            self.assertEqual(full["video_choice"], BASIC)

    def test_scoped_model_directions_and_budget_in_full_workflow(self):
        context = dict(**Settings(video_config=QUICK).model_dump(), completed=["storyboard"],
                       storyboard=[dict(scene_index=i, title=str(i), duration=5) for i in [1, 2, 3]])
        plan = plan_message("全片用 Mini 480p，第2镜用标准版 1080p", context)
        self.assertEqual(plan["scene_indexes"], [])
        self.assertEqual(plan["video_choice"], BASIC)
        self.assertEqual(plan["video_choices"], {2: FINE})
        plan = plan_message("第一镜用 Mini 480p，第二、三镜用 Fast 720p", context)
        self.assertEqual(plan["video_choices"], {1: BASIC, 2: QUICK, 3: QUICK})
        plan = plan_message("把第1镜改成720p", context)
        self.assertEqual(plan["video_choice"], QUICK)
        self.assertIn("¥3.48", plan_message("估算全片 Mini 480p 的视频价格", context)["reply"])
        self.assertIn("¥2.32", plan_message("第1、2镜用 Mini 480p 多少钱", context)["reply"])
        prices = plan_message("比较 Mini 和 Fast 720p 的价格", context)["reply"]
        self.assertIn("¥7.44", prices)
        self.assertIn("¥12.00", prices)
        self.assertNotIn("标准版", prices)
        prices = plan_message("这3镜用 Mini 480p 和 Fast 720p 各要多少钱", context)["reply"]
        self.assertIn("¥3.48", prices)
        self.assertIn("¥12.00", prices)
        self.assertEqual(prices.count("¥"), 2)
        merged = plan_message("用 Fast 720p 只给第2镜重新生成视频，镜头缓缓推进，视频预算5元", context)
        self.assertEqual(merged["instruction"], "镜头缓缓推进")
        self.assertEqual(merged["video_budget_fen"], 500)
        plan = plan_message("全流程用 Fast 720p，视频预算控制在12.50元以内", context)
        self.assertEqual(plan["video_budget_fen"], 1250)
        self.assertIn("video_generation", plan["nodes"])
        completed = {**context, "completed": list(DEPS)}
        cached = plan_message("全流程用 Fast 720p，视频预算12元", completed)
        self.assertIn("video_generation", cached["nodes"])
        self.assertNotIn("storyboard", cached["nodes"])
        self.assertEqual(cached["video_choice"], QUICK)
        self.assertTrue(cached["reuse_valid"])
        protected = plan_message("第2镜用 Fast 720p，只预览不生成视频", completed)
        self.assertFalse(protected["nodes"] or protected["changes"])
        self.assertIn("¥4.00", protected["reply"])
        selected = plan_message("选中的镜头用 Fast 720p 多少钱", {**context, "selected_shots": [1, 3]})
        self.assertIn("¥8.00", selected["reply"])
        self.assertFalse(plan_message("全流程用 Fast 720p，预算0.001元", context)["nodes"])
        self.assertFalse(plan_message("第1镜用Mini 480p，第1镜用Fast 720p", context)["nodes"])
        self.assertIsNone(plan_message("视频时长不超过10秒", context).get("video_budget_fen"))

    def test_all_modes_use_the_same_real_payload_builder_without_network(self):
        with patch("services.media.get_settings", return_value=AppSettings()):
            for mode in ("first_frame_only", "first_last_frame", "reference_image"):
                for spec in (BASIC, QUICK, FINE, dict(model=STANDARD, resolution="4k")):
                    with media_session(mock=False, frame_mode=mode, studio=(Path("."), "test", "9:16"),
                                       mute=True, video_spec=(spec["model"], spec["resolution"]), approved={"video": 1}):
                        svc = MediaService()
                        first, last = "data:image/png;base64,AAAA", "data:image/png;base64,BBBB"
                        multi = mode == "reference_image"
                        content = svc._build_seedance_content(prompt="镜头缓缓推进", reference_urls=[first, last] if multi else [],
                            first_frame_url=None if multi else first, last_frame_url=last if mode == "first_last_frame" else None)
                        data = svc._build_seedance_payload(content=content, duration=5)
                        self.assertEqual(data["content"][0]["type"], "text")
                        self.assertEqual([x["role"] for x in data["content"][1:]], {
                            "first_frame_only": ["first_frame"], "first_last_frame": ["first_frame", "last_frame"],
                            "reference_image": ["reference_image", "reference_image"]}[mode])
                        self.assertFalse(data["generate_audio"])
                        self.assertEqual({k: data[k] for k in spec}, spec)
                        self.assertEqual(data["ratio"], "9:16")
                        self.assertNotIn("camera_fixed", data)
                        self.assertNotIn("draft", data)
                        with self.assertRaisesRegex(ValueError, "4 至 15"):
                            svc._build_seedance_payload(content=[], duration=16)

    def test_bad_provider_reply_contains_spec_but_never_raw_response_or_retry(self):
        with patch("services.media.get_settings", return_value=AppSettings()), \
                media_session(mock=False, studio=(Path("."), "test", "16:9"), video_spec=(MINI, "480p")):
            svc = MediaService()
            payload = svc._build_seedance_payload(content=[], duration=5)
            for status, hint in ((400, "480p"), (403, "开通"), (429, "限流"), (502, "账单"), (200, "回执")):
                response = Mock(status_code=status, text="private input")
                response.json.side_effect = ValueError("private input")
                with patch.object(svc.budget, "check"), patch("requests.post", return_value=response) as post, \
                        self.assertRaisesRegex(ValueError, hint) as caught:
                    svc._ark_create_task(payload)
                post.assert_called_once()
                self.assertNotIn("private input", str(caught.exception))
                self.assertIn("未自动重试", str(caught.exception))


class VideoWorkbenchTests(unittest.TestCase):
    """Use a disposable vault, database, test keys and blocked HTTP transport."""
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"STUDIO_LOCAL_SESSION": "local-video-fixture",
                          "STUDIO_DB": str(self.root / "startup.db"), "STUDIO_MEMORY_ONLY": "1",
                          "STUDIO_ENABLE_REAL_MEDIA": "false", "MEDIA_ALLOW_REAL_VIDEO": "false"}))
        self.enterContext(patch.object(rack, "active", None))
        self.enterContext(patch.object(rack, "revision", "video-fixture"))
        self.enterContext(patch.object(rack, "vault", StudioVault(None)))
        self.network = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("network")))
        from api import studio
        self.harness = Harness(StudioStore(self.root / "project.db"))
        self.addCleanup(self.harness._tools.shutdown)
        self.addCleanup(self.harness._workers.shutdown)
        self.enterContext(patch.object(studio, "studio", self.harness))
        for module in ("services.media", "services.studio_generation", "services.asset_video", "graphs.loop_graph_retry",
                       "graphs.nodes.generate_ref_images_node"):
            self.enterContext(patch(f"{module}.get_settings", return_value=AppSettings()))
        app = FastAPI()
        app.include_router(studio.router)
        self.client = self.enterContext(TestClient(app, client=("127.0.0.1", 12345),
                                                    headers={"x-studio-local": "local-video-fixture"}))
        p = self.client.post("/studio/projects", json={"title": "低成本试镜", "settings": {
            "frame_mode": "first_frame_only", "ratio": "16:9", "user_request": "青瓷茶杯广告"}}).json()
        self.path = "/studio/projects/" + p["id"]
        self.post("/run", dict(nodes=list(DEPS)[:5], settings=p["settings"], revision=0))
        self.project = self.wait()
        self.key = save_image(self.root, p["id"], PIXEL)["key"]
        for i in (1, 2, 3):
            self.project = self.post("/frames", dict(revision=self.project["revision"], scene_index=i, first=self.key))

    def tearDown(self):
        self.network.assert_not_called()

    def post(self, suffix, data, status=200, confirmation=""):
        r = self.client.post(self.path + suffix, json=data, headers={"x-studio-confirm": confirmation})
        self.assertEqual(r.status_code, status, r.text[:600])
        return r.json()

    def wait(self, status="success"):
        for _ in range(500):
            state = self.client.get(self.path).json()
            job = state.get("artwork") or state["run"]
            if job["status"] != "running":
                self.assertEqual(job["status"], status, job["detail"])
                return state
            time.sleep(.02)
        self.fail("run did not complete")

    def configure(self, **fields):
        data = dict(revision=rack.revision, preferences={"video_limit": 3, **fields}, keys={"volcengine": "offline-test-only"})
        r = self.client.post("/studio/models", json=data)
        self.assertEqual(r.status_code, 200, r.text[:600])
        self.assertNotIn("offline-test-only", r.text)
        return r.json()

    def plan(self, **update):
        return dict({"revision": self.project["revision"], "settings": self.project["settings"],
                     "nodes": ["video_generation"]}, **update)

    def test_effective_scope_reuse_versions_and_adoption_preserve_frames(self):
        p = self.project
        self.project = self.post("/settings", dict(revision=p["revision"],
            settings={**p["settings"], "video_config": QUICK, "video_overrides": {2: FINE}}))
        self.assertEqual(p["outputs"], self.project["outputs"])
        preview = self.post("/preview", self.plan())
        self.assertEqual(preview["video_plan"]["estimated_fen"], 2039)
        self.assertFalse(preview["confirmation"])
        self.post("/run", preview["plan"])
        self.project = self.wait()
        rows = self.project["outputs"]["video_generation"]
        self.assertEqual([r["video_spec"]["resolution"] for r in rows], ["720p", "1080p", "720p"])
        self.assertIn("输出分辨率：1080p", rows[1]["description"])
        self.assertEqual(self.post("/preview", self.plan(reuse_valid=True))["video_plan"]["items"], [])
        skip = self.plan(reuse_valid=True, video_choice=BASIC, keep_existing_video=True)
        self.assertEqual(self.post("/preview", skip)["videos"], 0)
        selected = self.plan(reuse_valid=True, video_choice=QUICK)
        preview = self.post("/preview", selected)
        self.assertEqual(preview["scopes"]["video_generation"], [2])
        self.assertEqual(preview["video_plan"]["estimated_fen"], 400)
        self.post("/run", selected)
        current = self.wait()
        old_id = rows[1]["version_id"]
        self.assertEqual(current["video_versions"][0]["version_id"], old_id)
        self.assertEqual(current["outputs"]["video_generation"][1]["version_number"], 2)
        self.assertEqual(current["outputs"]["video_generation"][0], rows[0])
        lock = dict(node="video_generation", scene_index=2, locked=True)
        locked = self.post("/lock", {**lock, "revision": current["revision"]})
        pick = dict(scene_index=2, version_id=old_id)
        self.post("/video-version", dict(**pick, revision=locked["revision"]), 422)
        unlocked = self.post("/lock", {**lock, "locked": False, "revision": locked["revision"]})
        self.post("/video-version", {**pick, "revision": unlocked["revision"], "scene_index": 1}, 422)
        restored = self.post("/video-version", dict(**pick, revision=unlocked["revision"]))
        self.assertEqual(restored["outputs"]["video_generation"], rows)
        self.assertEqual(restored["video_versions"][0]["version_number"], 2)
        self.assertEqual(restored["outputs"]["generate_ref_images"], p["outputs"]["generate_ref_images"])

    def test_video_budget_scope_and_confirmation_never_enable_paid_media_implicitly(self):
        data = self.configure(video_budget_fen=347)
        self.assertEqual(data["preferences"]["video_model"], MINI)
        self.assertEqual(data["max_video_limit"], 60)
        plan = self.plan(real_video=True, video_budget_fen=9999)
        refused = self.post("/preview", plan)
        self.assertIn("超过本次预算", str(refused["errors"]))
        self.assertFalse(refused["confirmation"])
        self.post("/run", plan, 422)
        self.configure(video_budget_fen=348)
        approved = self.post("/preview", plan)
        self.assertEqual(approved["video_plan"]["budget_fen"], 348)
        self.assertTrue(approved["confirmation"])
        self.assertEqual(approved["video_plan"]["estimated_fen"], 348)
        for change in (dict(video_choice=QUICK), dict(video_budget_fen=200), dict(scene_indexes=[1]),
                       dict(video_choices={2: FINE}), dict(instruction="换镜头")):
            self.post("/run", {**plan, **change}, 422, approved["confirmation"])
        self.configure(video_limit=2)
        self.assertIn("超过本次上限", str(self.post("/preview", plan)["errors"]))
        self.configure(video_limit=3)
        self.post("/run", plan, 422, approved["confirmation"])
        self.assertEqual(self.client.get(self.path).json()["revision"], self.project["revision"])

    def test_cached_final_mix_does_not_hide_changes_to_a_single_shot(self):
        self.post("/run", self.plan(nodes=list(DEPS), reuse_valid=True))
        p = self.project = self.wait()
        self.assertFalse(self.post("/preview", self.plan(nodes=list(DEPS), reuse_valid=True))["scopes"])
        self.project = self.post("/settings", dict(revision=p["revision"],
            settings={**p["settings"], "video_overrides": {2: QUICK}}))
        plan = self.plan(nodes=list(DEPS), reuse_valid=True)
        self.assertFalse(self.post("/preview", dict(plan, keep_existing_video=True))["scopes"])
        preview = self.post("/preview", plan)
        self.assertEqual(preview["scopes"], {"video_generation": [2], "quality_check": [2], "timeline": [0],
                                             "video_integration": [0], "asset_management": [0]})
        self.assertEqual(preview["video_plan"]["estimated_fen"], 400)
        self.assertEqual((preview["images"], preview["videos"]), (0, 1))
        self.post("/run", plan)
        done = self.wait()
        self.assertEqual(done["outputs"]["generate_ref_images"], p["outputs"]["generate_ref_images"])
        self.assertEqual([r["version_number"] for r in done["outputs"]["video_generation"]], [1, 2, 1])

    def test_foreign_endpoint_has_no_guessed_price_and_budget_fails_closed(self):
        self.configure(video_model="ep-custom-test", video_budget_fen=3000)
        blocked = self.post("/preview", self.plan(real_video=True))
        self.assertFalse(blocked["confirmation"])
        self.assertIsNone(blocked["video_plan"]["estimated_fen"])
        self.assertIn("无法核算", str(blocked["errors"]))

    def test_interrupted_batch_reprices_remaining_shots_and_requires_fresh_approval(self):
        self.configure(video_budget_fen=5000)
        planned = self.post("/preview", self.plan(real_video=True, video_choices={1: FINE, 2: QUICK}))
        self.assertEqual(planned["video_plan"]["estimated_fen"], 1755)
        self.assertTrue(planned["confirmation"])
        # Restore a saved checkpoint without ever dispatching a paid tool.
        state = self.harness.get(self.project["id"])
        state["run"] = dict(id="f" * 32, status="paused", active=[], pending=["video_generation"],
                            remaining={"video_generation": [2, 3]}, plan=planned["plan"])
        state = self.harness.store.save(state, "离线检查点")
        self.configure(video_budget_fen=516)
        remaining = self.post("/resume-preview", dict(revision=state["revision"]))
        self.assertEqual(remaining["scopes"], {"video_generation": [2, 3]})
        self.assertEqual(remaining["video_plan"]["estimated_fen"], 516)
        self.assertEqual(remaining["video_plan"]["budget_fen"], 516)
        self.assertEqual(remaining["errors"], [])
        self.assertTrue(remaining["confirmation"])
        self.post("/run", remaining["plan"], 422, planned["confirmation"])
        self.assertEqual(self.harness.get(self.project["id"])["revision"], state["revision"])

    def test_preview_of_short_shot_is_allowed_offline_only(self):
        shots = self.project["outputs"]["storyboard"]
        shots[0]["duration"], shots[1]["duration"] = 3, 7
        edited = self.post("/edit/storyboard", dict(revision=self.project["revision"], value=shots))
        self.project = self.post("/frames", dict(revision=edited["revision"], scene_index=1, first=self.key))
        self.configure()
        plan = self.plan(scene_indexes=[1])
        dry = self.post("/preview", plan)
        self.assertEqual(dry["errors"], [])
        self.assertIn("4 至 15 秒", str(dry["video_plan"]["issues"]))
        paid = self.post("/preview", dict(plan, real_video=True))
        self.assertFalse(paid["confirmation"])
        self.assertIn("4 至 15 秒", str(paid["errors"]))
        padded = self.post("/preview", dict(plan, real_video=True, pad_short_video=True))
        self.assertTrue(padded["confirmation"])
        self.assertEqual(padded["video_plan"]["estimated_fen"], 92)
        self.assertEqual(padded["video_plan"]["seconds"], 3)
        self.assertEqual(padded["video_plan"]["request_seconds"], 4)
        self.assertEqual(padded["video_plan"]["items"][0]["request_duration"], 4)
        over = self.post("/preview", dict(plan, real_video=True, pad_short_video=True, video_budget_fen=91))
        self.assertFalse(over["confirmation"])
        self.assertIn("超过本次预算", str(over["errors"]))
        # A dry run still exercises the prompt builder and cut length.
        self.post("/run", dict(plan, pad_short_video=True))
        result = self.wait()
        take = result["outputs"]["video_generation"][0]
        self.assertEqual((take["duration"], take["source_duration"]), (3, 4))
        self.assertIn("前 3 秒内完成", take["description"])
        self.assertEqual(result["outputs"]["storyboard"], self.project["outputs"]["storyboard"])
        self.assertEqual(result["outputs"]["generate_ref_images"], self.project["outputs"]["generate_ref_images"])
        reply = self.post("/chat", dict(revision=result["revision"], message="第1镜用 Mini 480p 多少钱"))
        self.assertIn("¥0.92", reply["project"]["history"][-1]["content"])

    def test_director_scope_has_no_writer_or_image_calls(self):
        preview = self.post("/chat", dict(revision=self.project["revision"], message="只把第1、3镜重新生成1080p"))
        self.assertEqual(preview["video_plan"]["estimated_fen"], 2478)
        self.assertEqual(preview["images"], 0)
        self.assertEqual(preview["plan"]["nodes"], ["video_generation"])
        self.assertFalse(preview["real_media"])
        self.assertEqual(preview["plan"]["settings"], self.project["settings"])

    def test_chat_estimate_and_mixed_preview_agree_without_dispatch(self):
        message = "全片用 Mini 480p，第2镜用标准版 1080p"
        chat = self.post("/chat", dict(revision=self.project["revision"], message=message + "，多少钱？"))
        project = chat["project"]
        self.assertEqual(project["outputs"], self.project["outputs"])
        self.assertEqual(project["run"], self.project["run"])
        preview = self.post("/chat", dict(revision=project["revision"], message=message))
        self.assertEqual(preview["video_plan"]["estimated_fen"], 1471)
        self.assertIn("合计约 ¥14.71", project["history"][-1]["content"])
        self.assertEqual(preview["scopes"], {"video_generation": [1, 2, 3]})
        self.assertFalse(preview["real_media"])
        self.assertFalse(preview["confirmation"])

    def test_review_old_frames_preserves_provenance_and_excludes_unselected_shots(self):
        state = self.harness.get(self.project["id"])
        frames = state["outputs"]["generate_ref_images"]
        frames[0].update(generation_metadata={"prompts": {"first_frame": "旧版茶杯"}},
                         bindings=[{"name": "青瓷杯", "id": "old", "version": 3}])
        state["valid"]["generate_ref_images"] = []
        before = self.harness.store.save(state, "更新造型")
        req = dict(revision=before["revision"], scene_indexes=[3, 1])
        for invalid in ([], [1, 1], [0], [4], [True], [1, 5]):
            self.post("/frames/review", {**req, "scene_indexes": invalid}, 422)
        reviewed = self.post("/frames/review", req)
        self.assertEqual(reviewed["valid"]["generate_ref_images"], [1, 3])
        self.assertEqual(reviewed["outputs"], before["outputs"])
        self.assertEqual(reviewed["settings"], before["settings"])
        self.assertEqual(reviewed["revision"], before["revision"] + 1)
        self.assertIsNone(reviewed["run"])
        self.post("/frames/review", req, 409)
        self.post("/frames/review", dict(req, revision=reviewed["revision"]), 422)
        self.project = reviewed
        preview = self.post("/preview", self.plan(scene_indexes=[1, 3]))
        self.assertFalse(preview["errors"] or preview["confirmation"] or preview["real_media"])
        self.assertEqual((preview["images"], preview["videos"]), (0, 2))
        self.assertTrue(self.post("/preview", self.plan(scene_indexes=[2]))["errors"])

    def test_review_fails_atomically_if_a_file_is_missing_or_a_tail_is_required(self):
        for cause in ("missing", "simulated", "needs_tail", "locked"):
            with self.subTest(cause=cause):
                state = self.harness.get(self.project["id"])
                state["valid"]["generate_ref_images"] = []
                state["outputs"]["generate_ref_images"] = self.project["outputs"]["generate_ref_images"].copy()
                state["settings"]["frame_overrides"] = {}
                state["locks"] = {}
                if cause == "needs_tail":
                    state["settings"]["frame_overrides"] = {2: "first_last_frame"}
                elif cause == "locked":
                    state["locks"]["video_generation"] = [2]
                else:
                    uri = "mock://test" if cause == "simulated" else "studio-reference://" + "0" * 64 + ".png"
                    state["outputs"]["generate_ref_images"][1] = dict(state["outputs"]["generate_ref_images"][1],
                                                                     first_frame_url=uri)
                before = self.harness.store.save(state, "离线文件检查")
                self.post("/frames/review", dict(revision=before["revision"], scene_indexes=[1, 2]), 422)
                actual = self.harness.get(self.project["id"])
                self.assertEqual(actual["revision"], before["revision"])
                self.assertEqual(actual["valid"]["generate_ref_images"], [])

    def test_asset_canvas_uses_same_default_price_and_rejects_changed_resolution(self):
        p = self.post("/assets", dict(revision=self.project["revision"], card={
            "name": "青瓷杯", "kind": "object", "locked": True, "match_mode": "auto",
            "references": [dict(key=self.key, view="正面")]}))
        req = dict(revision=p["revision"], card_ids=[p["assets"][0]["id"]], duration=5, action="镜头缓缓推进")
        self.configure(video_budget_fen=200)
        preview = self.post("/asset-video/preview", req)
        self.assertEqual(preview["resolution"], "480p")
        self.assertEqual(preview["estimate"]["estimated_fen"], 116)
        self.assertTrue(preview["confirmation"])
        tight = self.post("/asset-video/preview", dict(req, video_budget_fen=115))
        self.assertFalse(tight["confirmation"])
        self.assertIn("超过本次预算", str(tight["errors"]))
        self.assertEqual(self.post("/asset-video/preview", dict(req, video_budget_fen=999))["budget_fen"], 200)
        expensive = self.post("/asset-video/preview", dict(req, video_choice=FINE))
        self.assertFalse(expensive["confirmation"])
        self.assertIn("超过本次预算", str(expensive["errors"]))
        self.configure(video_budget_fen=10000)
        preview = self.post("/asset-video/preview", req)
        self.post("/asset-video/run", dict(req, video_choice=QUICK), 422, preview["confirmation"])
        self.assertEqual(self.client.get(self.path).json()["revision"], p["revision"])
