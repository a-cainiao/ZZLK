"""No network: user key management and the workbench-only provider boundary."""
import json
import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from services.studio_models import ModelRack, Update, current_text, rack, text_profile
from services.studio_vault import StudioVault
from services.media_policy import MediaBudget, MediaPolicyError, media_session
from services.llm import merge_llm_settings
from services.media import MediaService
from services.shot_design import MAX_IMAGES_PER_RUN, MAX_SHOTS
from settings import AppSettings

SECRET = "fixture-do-not-echo-credential"
HEADER = {"x-studio-local": "test-proxy-token"}
SEEDREAM_55 = "doubao-seedream-5-5-261028"
PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="


class ModelSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_LOCAL_SESSION": HEADER["x-studio-local"], "STUDIO_MEMORY_ONLY": "1",
            "STUDIO_DB": str(self.root / "test.sqlite3"),
            "MEDIA_ALLOW_REAL_IMAGES": "false", "MEDIA_ALLOW_REAL_VIDEO": "false",
        }))
        self.enterContext(patch.object(rack, "active", None))
        self.enterContext(patch.object(rack, "revision", "test-revision"))
        self.enterContext(patch.object(rack, "vault", StudioVault(None)))
        self.values = self.enterContext(patch("services.studio_models._project_values", return_value={}))
        self.http = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("network")))
        from api import studio
        from services.studio_store import StudioStore
        from harness.studio import Harness
        harness = Harness(StudioStore(self.root / "cases.db"))
        self.addCleanup(harness._tools.shutdown)
        self.addCleanup(harness._workers.shutdown)
        self.enterContext(patch.object(studio, "studio", harness))
        self.enterContext(patch("services.llm.get_settings", return_value=AppSettings()))
        self.enterContext(patch("services.media.get_settings", return_value=AppSettings()))
        self.enterContext(patch("graphs.nodes.generate_ref_images_node.get_settings", return_value=AppSettings()))
        app = FastAPI()
        app.include_router(studio.router)
        self.client = self.enterContext(TestClient(app, client=("127.0.0.1", 12345), headers=HEADER))

    def save(self, prefs, *, keys=None, remove=None, status=200):
        data = {"preferences":prefs,"keys":keys or {},"revision":rack.revision,"remove":remove or []}
        result = self.client.post("/studio/models",json=data)
        self.assertNotIn(SECRET, result.text)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def test_proxy_only_and_no_reflection_on_invalid_payload(self):
        for url in ("/studio/models", "/studio/models/probe"):
            response = self.client.post(url, json={"keys":{"volcengine":SECRET}}, headers={"x-studio-local":"other"})
            self.assertEqual(response.status_code,403)
            self.assertNotIn(SECRET, response.text)
            invalid = self.client.post(url, content=b'{"key":"' + SECRET.encode(), headers={"content-type":"application/json"})
            self.assertEqual(invalid.status_code,422)
            self.assertNotIn(SECRET, invalid.text)
        for limit in (-1, MAX_IMAGES_PER_RUN + 1, 1.5, "6", True, None):
            with self.subTest(limit=limit):
                error = self.save({"image_limit": limit}, keys={"volcengine": SECRET}, status=422)
                self.assertIn(f"0 至 {MAX_IMAGES_PER_RUN}", error["detail"])
        for limit in (-1, MAX_SHOTS + 1, True, "1", 1.5, None):
            self.save({"video_limit": limit}, keys={"volcengine": SECRET}, status=422)
        self.save({"text_enabled":True},status=422)
        self.save({"image_limit": 3}, status=422)  # No key persisted on any failed update.
        self.assertIsNone(rack.active)
        self.assertEqual(self.client.get("/studio/models").headers["cache-control"],"no-store")
        self.http.assert_not_called()

    def test_adjustable_limit_counts_frames_and_requires_fresh_confirmation(self):
        initial = self.client.get("/studio/models").json()
        self.assertEqual(initial["max_image_limit"], MAX_SHOTS * 2)
        self.assertEqual(initial["preferences"]["image_limit"], 0)
        settings = {"scene_count": 6, "duration_seconds": 30, "frame_mode": "first_frame_only",
                    "frame_overrides": {str(i): "first_last_frame" for i in (2, 3, 6)}}
        project = self.client.post("/studio/projects", json={"title": "六镜混合参考帧", "settings": settings}).json()
        path = "/studio/projects/" + project["id"]
        plan = {"revision": 0, "settings": settings, "real_images": True,
                "nodes": ["brief", "outline_gen", "story_gen", "key_elements", "storyboard",
                          "asset_binding", "generate_ref_images"]}
        self.save({"image_limit": 8}, keys={"volcengine": SECRET})
        blocked = self.client.post(path + "/preview", json=plan).json()
        self.assertEqual((blocked["images"], blocked["videos"], blocked["confirmation"]), (9, 0, ""))
        self.assertIn("超过本次上限 8 张", blocked["errors"][0])
        self.assertEqual(self.client.post(path + "/run", json=plan).status_code, 422)
        self.save({"image_limit": 9})
        self.assertEqual(self.client.get("/studio").json()["media"], {"images": 9, "videos": 0})
        preview = self.client.post(path + "/preview", json=plan).json()
        self.assertEqual((preview["images"], preview["errors"]), (9, []))
        self.assertTrue(preview["confirmation"])
        self.assertEqual(self.client.post(path + "/run", json=plan).status_code, 422)
        self.save({"image_limit": MAX_IMAGES_PER_RUN})
        stale = self.client.post(path + "/run", json=plan, headers={"x-studio-confirm": preview["confirmation"]})
        self.assertEqual(stale.status_code, 422)
        self.assertIn("重新预览", stale.text)
        single = self.client.post(path + "/preview", json={**plan, "scene_indexes": [1]}).json()
        self.assertEqual((single["images"], single["videos"], single["errors"]), (1, 0, []))
        self.assertEqual(self.client.get(path).json()["revision"], 0)
        self.assertEqual(ModelRack(rack.vault).status()["preferences"]["image_limit"], 0)
        self.save({"image_limit": 0})
        self.assertFalse(self.client.post(path + "/preview", json=plan).json()["confirmation"])
        self.http.assert_not_called()

    def test_update_rotate_remove_and_disabled_after_restart(self):
        state = self.save({"text_enabled":True,"image_limit":1},keys={"volcengine":SECRET})
        self.assertTrue(state["providers"]["volcengine"]["local"])
        self.assertNotIn(SECRET, str(state))
        self.assertNotIn(SECRET, self.client.get("/studio").text)
        self.assertIsNone(current_text())
        with text_profile(True):
            self.assertEqual(merge_llm_settings().api_key, SECRET)
        self.assertIsNone(current_text())
        self.assertIsNone(merge_llm_settings().api_key)
        self.save({"text_enabled":True})
        self.assertEqual(rack.active.text.api_key,SECRET)
        self.save({"text_enabled":True},keys={"volcengine":"new-fixture-only"})
        self.assertEqual(rack.active.text.api_key,"new-fixture-only")
        other = ModelRack(rack.vault)
        self.assertFalse(other.status()["preferences"]["text_enabled"])
        self.assertTrue(other.status()["providers"]["volcengine"]["local"])
        state = self.save({},remove=["volcengine"])
        self.assertFalse(state["providers"]["volcengine"]["local"])
        self.assertFalse(rack.vault.read()["keys"])
        self.http.assert_not_called()

    def test_multi_shot_limit_and_interrupted_batch_only_confirm_remaining_images(self):
        """Use a fixed pixel fixture for all frames. Never contact a provider."""
        import requests
        self.save({"image_limit": 5}, keys={"volcengine": SECRET})
        settings = {"scene_count": 4, "duration_seconds": 20, "frame_mode": "first_frame_only",
                    "frame_overrides": {"2": "first_last_frame"}}
        project = self.client.post("/studio/projects", json={"title": "中断与续跑", "settings": settings}).json()
        path = "/studio/projects/" + project["id"]
        plan = {"revision": 0, "settings": settings, "real_images": True,
                "nodes": ["brief", "outline_gen", "story_gen", "key_elements", "storyboard",
                          "asset_binding", "generate_ref_images"]}
        pixel = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="
        submitted = []

        def fixture(url, **kwargs):
            self.assertTrue(url.endswith("/images/generations"))
            payload = kwargs["json"]
            count = payload.get("sequential_image_generation_options", {}).get("max_images", payload["n"])
            submitted.append(count)
            if len(submitted) == 3:
                raise requests.Timeout()
            response = Mock(status_code=200)
            response.json.return_value = {"data": [{"b64_json": pixel}] * count}
            return response

        def run_confirmed(estimate):
            response = self.client.post(path + "/run", json=estimate["plan"],
                                        headers={"x-studio-confirm": estimate["confirmation"]})
            self.assertEqual(response.status_code, 200, response.text)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["run"]["status"] != "running":
                    return state
                time.sleep(.02)
            self.fail("未收到本地模拟任务结果")

        with patch("requests.post", side_effect=fixture):
            estimate = self.client.post(path + "/preview", json=plan).json()
            self.assertEqual((estimate["images"], estimate["videos"], estimate["errors"]), (5, 0, []))
            interrupted = run_confirmed(estimate)
            self.assertEqual(interrupted["run"]["status"], "failed")
            self.assertEqual(interrupted["valid"]["generate_ref_images"], [1, 2])
            self.assertEqual(submitted, [1, 2, 1])
            resume = {"revision": interrupted["revision"]}
            self.save({"image_limit": 1})
            blocked = self.client.post(path + "/resume-preview", json=resume).json()
            self.assertEqual((blocked["images"], blocked["confirmation"]), (2, ""))
            self.assertIn("超过本次上限 1 张", blocked["errors"][0])
            mock = dict(blocked["plan"], real_images=False)
            dry = self.client.post(path + "/preview", json=mock).json()
            self.assertIn("核对", str(dry["errors"]))
            self.assertEqual(self.client.post(path + "/run", json=mock).status_code, 422)
            self.save({"image_limit": 2})
            remaining = self.client.post(path + "/resume-preview", json=resume).json()
            self.assertEqual(remaining["scopes"], {"generate_ref_images": [3, 4]})
            self.assertFalse(remaining["confirmation"])
            self.assertIn("核对", str(remaining["errors"]))
            self.assertEqual(self.client.post(path + "/resume", json=resume).status_code, 422)
            ledger = self.client.get(path + "/usage").json()
            uncertain, = [op for op in ledger["operations"] if op["status"] == "unknown"]
            self.assertEqual(uncertain["scene"], 3)
            self.assertEqual(ledger["budgets"]["session"]["used"]["images"], 4)
            check = path + "/operations/" + uncertain["id"] + "/reconcile"
            self.assertEqual(self.client.post(check, json=dict(resume, action="recover")).status_code, 422)
            reconciled = self.client.post(check, json=dict(resume, action="released", note="模拟后台确认未收单"))
            self.assertEqual(reconciled.status_code, 200, reconciled.text)
            resume["revision"] = reconciled.json()["revision"]
            remaining = self.client.post(path + "/resume-preview", json=resume).json()
            self.assertEqual((remaining["images"], remaining["errors"]), (2, []))
            self.assertEqual(self.client.post(path + "/resume", json=resume).status_code, 422)
            self.assertEqual(submitted, [1, 2, 1])
            done = run_confirmed(remaining)
            self.assertEqual(done["run"]["status"], "success", done["run"]["detail"])
            self.assertEqual(done["valid"]["generate_ref_images"], [1, 2, 3, 4])
            self.assertEqual(done["outputs"]["generate_ref_images"][:2],
                             interrupted["outputs"]["generate_ref_images"])
            self.assertEqual(submitted, [1, 2, 1, 1, 1])
            self.assertIn("真实产物 2 张图、0 段视频", done["run"]["detail"])
        self.http.assert_not_called()

    def test_use_existing_credentials_without_copying_or_redirecting(self):
        self.values.return_value={"VOLCENGINE_API_KEY":SECRET}
        prefs = {"text_enabled":True,"sources":{"volcengine":"environment"},"image_limit":1}
        self.save(prefs)
        self.assertNotIn(SECRET, str(rack.vault.read()))
        self.assertEqual(rack.active.text.api_key,SECRET)
        self.assertEqual(rack.active.media_key,SECRET)
        self.values.return_value["VOLCENGINE_BASE_URL"]="https://custom.example/v1"
        self.save(prefs,status=422)
        self.http.assert_not_called()

    def test_probe_only_requests_models_and_redacts_errors(self):
        data={"provider":"volcengine","source":"local","key":SECRET}
        with patch("services.studio_models.requests.get") as request:
            response=request.return_value.__enter__.return_value
            response.status_code=200
            response.iter_content.return_value=[json.dumps({"data":[{"id":"test-1"},{"id":SECRET}]}).encode()]
            result=self.client.post("/studio/models/probe",json=data)
            self.assertEqual(result.json(),{"count":1,"models":["test-1"]})
            self.assertEqual(request.call_args.args[0],"https://ark.cn-beijing.volces.com/api/v3/models")
            self.assertFalse(request.call_args.kwargs["allow_redirects"])
            self.assertEqual(request.call_args.kwargs["headers"]["Authorization"],"Bearer "+SECRET)
            response.status_code=401
            result=self.client.post("/studio/models/probe",json=data)
            self.assertEqual(result.status_code,422)
            self.assertNotIn(SECRET,result.text)
        self.assertEqual(rack.vault.read(),{})
        self.http.assert_not_called()

    def test_legacy_and_mock_never_inherit_local_media_key(self):
        self.save({"image_limit":1,"image_model":"example-image"},keys={"volcengine":SECRET})
        self.assertEqual(self.client.get("/studio").json()["media"], {"images":1,"videos":0})
        self.assertIsNone(MediaService().video_settings.api_key)
        with self.assertRaises(MediaPolicyError):
            MediaBudget().check("image",1)
        with media_session(mock=False,studio=(self.root,"a"*32,"9:16"),approved={"image":1}):
            media=MediaService()
            self.assertEqual(media.video_settings.api_key,SECRET)
            self.assertEqual(media.image_settings.model,"example-image")
            self.assertEqual(media.settings.provider,"volcengine")
            media.budget.check("image",1,reserve=True)
            with self.assertRaises(MediaPolicyError):
                media.budget.check("image",1)
            with self.assertRaises(MediaPolicyError):
                media.budget.check("video",1)
        self.http.assert_not_called()

    def test_sample_is_capped_independent_and_never_retried(self):
        import requests
        url="/studio/models/sample"
        self.save({"text_enabled":True},keys={"volcengine":SECRET})
        self.assertEqual(self.client.post(url,json={"revision":rack.revision}).status_code,422)
        result=Mock(status_code=200)
        result.json.return_value={"output_text":"连接成功"+SECRET}
        body={"revision":rack.revision,"confirm":"one-text-request"}
        with patch("requests.post",return_value=result) as request:
            sample=self.client.post(url,json=body)
            self.assertTrue(sample.json()["success"])
            self.assertNotIn(SECRET,sample.text)
            request.assert_called_once()
            args=request.call_args.kwargs
            self.assertEqual(args["json"]["max_output_tokens"],96)
            self.assertEqual(len(args["json"]["input"]),1)
            self.assertFalse(args["allow_redirects"])
        with patch("requests.post",side_effect=requests.Timeout(SECRET)) as request:
            sample=self.client.post(url,json=body)
            self.assertEqual(sample.status_code,422)
            self.assertNotIn(SECRET,sample.text)
            request.assert_called_once()
        self.save({})
        self.assertEqual(self.client.post(url,json=body).status_code,422)
        self.http.assert_not_called()

    def test_dashscope_non_streaming_probe_and_step_report_only_token_counts(self):
        model = "qwen3.7-plus-2026-05-26"
        self.save({"text_provider": "dashscope", "text_model": model, "text_enabled": True},
                  keys={"dashscope": SECRET})
        response = Mock(status_code=200)
        response.json.return_value = {
            "choices": [{"message": {"content": "连接成功", "reasoning_content": SECRET}}],
            "usage": {"prompt_tokens": 22, "completion_tokens": 8, "metadata": SECRET},
        }
        with patch("requests.post", return_value=response) as send:
            sample = self.client.post("/studio/models/sample", json={
                "revision": rack.revision, "confirm": "one-text-request",
            })
            self.assertEqual(sample.status_code, 200)
            self.assertEqual(sample.json()["usage"], {"input_tokens": 22, "output_tokens": 8, "total_tokens": 30})
            self.assertNotIn(SECRET, sample.text)
            self.assertNotIn("连接成功", sample.text)
            self.assertEqual(send.call_args.kwargs["json"]["max_tokens"], 96)
            self.assertFalse(send.call_args.kwargs["json"]["enable_thinking"])
            self.assertFalse(send.call_args.kwargs["allow_redirects"])
            self.assertEqual(send.call_count, 1)
            project = self.client.post("/studio/projects", json={"title": "试用"}).json()
            path = "/studio/projects/" + project["id"]
            response.json.return_value["choices"][0]["message"]["content"] = json.dumps({
                "nodes": ["brief"], "reply": "策划主题"
            })
            preview = self.client.post(path + "/chat", json={
                "revision": 0, "message": "进行主题策划", "use_llm": True,
            }).json()
            self.assertEqual(preview["planning_calls"][0]["purpose"], "导演规划")
            self.assertEqual(preview["max_text_requests"], 2)
            self.assertEqual(preview["models"]["brief"], "阿里云百炼 · " + model)
            response.json.return_value["choices"][0]["message"]["content"] = json.dumps({
                "concept": "湖畔", "hook": "雨声", "visual_style": "清新",
                "sound_design": "环境音", "ending": "日出",
            })
            started = self.client.post(path + "/run", json=preview["plan"],
                                       headers={"x-studio-models": preview["models_revision"]})
            self.assertEqual(started.status_code, 200, started.text)
            for _ in range(200):
                project = self.client.get(path).json()
                if project["run"]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(project["run"]["status"], "success", project["run"]["detail"])
            self.assertEqual(send.call_count, 3)
            self.assertEqual(send.call_args.args[0], "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions")
            self.assertEqual(send.call_args.kwargs["json"]["model"], model)
            self.assertFalse(send.call_args.kwargs["json"]["enable_thinking"])
            self.assertNotIn("max_tokens", send.call_args.kwargs["json"])
            entry = project["logs"][-1]
            self.assertEqual(entry["calls"][0]["purpose"], "创意策划")
            self.assertEqual(entry["calls"][0]["total_tokens"], 30)
            self.assertEqual(len(entry["calls"]), 1)
            self.assertNotIn(SECRET, str(project))
            self.assertNotIn(SECRET, self.client.get(path + "/trace/" + str(entry["revision"])).text)
        self.http.assert_not_called()

    def test_stale_page_and_inflight_planner_never_use_replaced_credentials(self):
        prefs = {"text_enabled": True, "text_provider": "openai", "text_model": "test-model"}
        self.save(prefs, keys={"openai": SECRET})
        old = rack.revision
        with rack.operation(old):
            self.save({}, remove=["openai"], status=422)
            self.assertEqual(rack.revision, old)
        self.save(prefs, keys={"openai": "replaced-fixture-value"})
        project = self.client.post("/studio/projects", json={"title": "模型版本"}).json()
        path = "/studio/projects/" + project["id"]
        for action in ("chat", "preview", "run", "resume", "resume-preview"):
            stale = self.client.post(path + "/" + action, json={"use_llm": True, "revision": 0},
                                     headers={"x-studio-models": old})
            self.assertEqual(stale.status_code, 409)
            self.assertIn("模型设置已更新", stale.text)
        self.assertEqual(rack.in_use, 0)
        self.http.assert_not_called()

    def test_local_text_profile_has_no_transport_fallback_or_stage_redirect(self):
        import requests
        from services.llm import get_llm_service
        self.save({"text_enabled": True, "text_provider": "openai", "text_model": "test-model"},
                  keys={"openai": SECRET})
        with text_profile(True), patch("requests.post", side_effect=requests.Timeout(SECRET)) as send:
            service = get_llm_service({"base_url": "https://example.invalid", "provider": "kimi"})
            with self.assertRaisesRegex(ValueError, "不会自动重试") as error:
                service.invoke_raw(system_prompt="", user_prompt="测试", purpose="director")
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[0], "https://api.openai.com/v1/chat/completions")
            self.assertNotIn(SECRET, str(error.exception))
            self.assertNotIn(SECRET, repr(service.settings))
        self.http.assert_not_called()

    def test_single_image_mocked_transport_and_signed_scope(self):
        self.save({"image_limit":1},keys={"volcengine":SECRET})
        project = self.client.post("/studio/projects", json={"title":"图片单镜检查"}).json()
        path="/studio/projects/"+project["id"]
        preview = self.client.post(path+"/chat",json={"revision":0,"message":"只给第2镜生成首帧"}).json()
        plan = {**preview["plan"],"real_images":True}
        signed = self.client.post(path+"/preview",json=plan).json()
        self.assertEqual(signed["errors"],[])
        self.assertEqual(signed["images"],1)
        self.assertEqual(signed["videos"],0)
        self.assertEqual(list(signed["models"]), ["generate_ref_images"])
        self.assertNotIn(SECRET,str(signed["models"]))
        self.assertEqual(self.client.post(path+"/run",json=plan).status_code,422)
        self.save({"image_limit":1})
        stale = self.client.post(path+"/run",json=plan,headers={"x-studio-confirm":signed["confirmation"]})
        self.assertEqual(stale.status_code,422)
        signed = self.client.post(path+"/preview",json=plan).json()
        with patch("requests.post") as submit:
            submit.return_value.status_code = 200
            submit.return_value.json.return_value={"data":[{"b64_json":
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="}]}
            result=self.client.post(path+"/run",json=plan,headers={"x-studio-confirm":signed["confirmation"]})
            self.assertEqual(result.status_code,200,result.text)
            for _ in range(200):
                response=self.client.get(path)
                state=response.json()
                if state["run"]["status"]!="running":
                    break
                time.sleep(.02)
            self.assertEqual(state["run"]["status"],"success",state["run"]["detail"])
            submit.assert_called_once()
            self.assertTrue(submit.call_args.args[0].endswith("/images/generations"))
            self.assertEqual(submit.call_args.kwargs["json"]["size"], "1440x2560")
            self.assertEqual(submit.call_args.kwargs["json"]["sequential_image_generation"], "disabled")
            self.assertEqual(submit.call_args.kwargs["headers"]["Authorization"],"Bearer "+SECRET)
            self.assertNotIn(SECRET,response.text)
            self.assertEqual(state["logs"][-1]["model"],signed["models"]["generate_ref_images"])
            self.assertNotIn(SECRET,self.client.get(path+"/trace/"+str(state["logs"][-1]["revision"])).text)
            self.assertTrue(state["outputs"]["generate_ref_images"][0]["first_frame_url"].startswith("studio-reference://"))
        self.http.assert_not_called()

    def test_seedream_55_first_then_last_are_two_separate_bounded_calls(self):
        self.save({"image_limit": 2, "image_model": SEEDREAM_55}, keys={"volcengine": SECRET})
        project = self.client.post("/studio/projects", json={"title": "单图模型的首尾帧"}).json()
        path = "/studio/projects/" + project["id"]
        plan = self.client.post(path + "/chat", json={"revision": 0, "message": "只给第1镜做首尾帧"}).json()["plan"]
        plan["real_images"] = True
        signed = self.client.post(path + "/preview", json=plan).json()
        self.assertEqual((signed["errors"], signed["images"], signed["image_requests"], signed["videos"]), ([], 2, 2, 0))
        with patch("requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"data": [{"b64_json": PIXEL}]}
            response = self.client.post(path + "/run", json=plan, headers={"x-studio-confirm": signed["confirmation"]})
            self.assertEqual(response.status_code, 200, response.text)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["run"]["status"] != "running":
                    break
                time.sleep(.02)
        self.assertEqual(state["run"]["status"], "success", state["run"]["detail"])
        self.assertEqual(post.call_count, 2)
        first, last = [call.kwargs["json"] for call in post.call_args_list]
        self.assertEqual(set(first), {"model", "size", "prompt", "response_format", "output_format", "watermark"})
        self.assertEqual(set(last), {*first, "image"})
        self.assertEqual(first["size"], "1584x2816")
        self.assertEqual(first["model"], SEEDREAM_55)
        self.assertEqual(first["response_format"], "b64_json")
        self.assertIn("首帧状态", first["prompt"])
        self.assertIn("尾帧状态", last["prompt"])
        self.assertEqual(last["image"], "data:image/png;base64," + PIXEL)
        row, = state["outputs"]["generate_ref_images"]
        self.assertTrue(row["last_frame_url"].startswith("studio-reference://"))
        self.assertEqual(row["generation_metadata"]["reference_pair_mode"], "independent")
        self.assertNotIn(PIXEL, str(state))
        self.assertNotIn(SECRET, str(state))
        self.http.assert_not_called()

    def test_seedream_55_sends_one_image_for_two_locked_subjects(self):
        import base64
        from graphs.studio import Plan, Settings
        from services.studio_assets import save_image
        from tools.production import Task, reference_frames

        self.save({"image_limit": 1, "image_model": SEEDREAM_55}, keys={"volcengine": SECRET})
        project = "a" * 32
        key = save_image(self.root, project, base64.b64decode(PIXEL))["key"]
        plan = Plan(revision=0, settings=Settings(frame_mode="first_frame_only"),
                    nodes=["generate_ref_images"], scene_indexes=[2], real_images=True)
        assets = [{"id": str(i), "name": name, "kind": "object", "description": detail,
                   "references": [{"view": "第 1 镜首帧", "key": key}]}
                  for i, (name, detail) in enumerate([("玻璃杯", "厚底"), ("茶叶", "仅一片")])]
        task = Task(plan, {"_project": (self.root, project),
                          "storyboard": [{"scene_index": 2, "first_frame_intent": "水流刚接触杯底"}],
                          "asset_binding": [{"scene_index": 2, "assets": assets}]}, [2])
        with patch("requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"data": [{"b64_json": PIXEL}]}
            row, = reference_frames(task)
        post.assert_called_once()
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["image"], "data:image/png;base64," + PIXEL)
        self.assertRegex(body["prompt"], "参考图1：.*玻璃杯.*茶叶")
        self.assertNotIn("参考图2", body["prompt"])
        self.assertIn("仅一片", body["prompt"])
        self.assertEqual(row["generation_metadata"]["asset_reference_count"], 1)
        self.assertNotIn(PIXEL, str(row))
        self.http.assert_not_called()

    def test_seedream_55_rejects_excess_inputs_and_insufficient_budget_before_first_image(self):
        self.save({"image_limit": 2, "image_model": SEEDREAM_55}, keys={"volcengine": SECRET})
        pair = dict(scene_index=1, first_frame_prompt="first", last_frame_prompt="last", pair_prompt="pair")
        with media_session(mock=False, studio=(self.root, "a"*32, "16:9"), approved={"image": 1}):
            service = MediaService()
            with self.assertRaises(MediaPolicyError):
                service.generate_reference_image_pair(**pair)
            refs = ["studio-reference://" + str(i) for i in range(11)]
            with self.assertRaisesRegex(ValueError, "最多可用 9 张"):
                service.generate_reference_image_pair(**pair, reference_urls=refs[:10])
            with self.assertRaisesRegex(ValueError, "最多可用 10 张"):
                service.generate_reference_image_artifact(scene_index=1, prompt="first", image_type="first_frame",
                                                          reference_urls=refs)
            multi = service._build_seedream_image_payload(prompt="test", reference_urls=refs[:2])
            self.assertEqual(multi["image"], refs[:2])
            self.assertEqual(multi["size"], "2816x1584")
            with self.assertRaisesRegex(ValueError, "仅支持单图"):
                service._build_seedream_image_payload(prompt="test", reference_urls=[], sequential=True)
        self.http.assert_not_called()

    def test_seedream_55_tail_rejection_keeps_the_first_image_and_its_error(self):
        from services.media_policy import IncompleteImagePair
        self.save({"image_limit": 2, "image_model": SEEDREAM_55}, keys={"volcengine": SECRET})
        first = Mock(status_code=200)
        first.json.return_value = {"data": [{"b64_json": PIXEL}]}
        tail = Mock(status_code=400, headers={})
        tail.json.return_value = {"error": {"code": "InvalidParameter", "param": "image", "message": SECRET}}
        with media_session(mock=False, studio=(self.root, "a"*32, "9:16"), approved={"image": 2}), patch(
            "requests.post", side_effect=[first, tail]
        ) as submit:
            with self.assertRaises(IncompleteImagePair) as error:
                MediaService().generate_reference_image_pair(
                    scene_index=1, first_frame_prompt="first", last_frame_prompt="last", pair_prompt="pair")
            self.assertIn("参数 image", str(error.exception))
            self.assertNotIn(SECRET, str(error.exception))
            self.assertTrue(error.exception.first.startswith("studio-reference://"))
            self.assertEqual(submit.call_count, 2)
        self.http.assert_not_called()

    def test_ark_image_errors_report_known_fields_only_and_never_retry(self):
        self.save({"image_limit": 1, "image_model": SEEDREAM_55}, keys={"volcengine": SECRET})
        for status, error, expected in [
            (400, {"code": "InvalidParameter", "message": "The parameter 'sequential_image_generation' is invalid. " + SECRET}, "参数 sequential_image_generation"),
            (400, {"code": "InvalidParameter", "param": "size", "message": SECRET}, "总像素"),
            (400, {"code": "InvalidImageURL.InvalidFormat", "message": SECRET}, "参考图片"),
            (404, {"code": "ModelNotOpen", "message": SECRET}, "开通该模型"),
            (400, {"code": SECRET, "param": SECRET, "message": SECRET}, "HTTP 400"),
            (200, {"code": "OutputImageSensitiveContentDetected", "message": SECRET}, "输出图片未通过"),
        ]:
            with self.subTest(expected=expected), media_session(
                mock=False, studio=(self.root, "a"*32, "9:16"), approved={"image": 1}
            ), patch("requests.post") as submit:
                submit.return_value.status_code = status
                submit.return_value.headers = {"X-Request-Id": "202612141122334455abcd"}
                submit.return_value.json.return_value = {"error": error}
                with self.assertRaisesRegex(ValueError, expected) as exc:
                    MediaService().generate_reference_image(scene_index=1, prompt="test", image_type="first_frame")
                self.assertNotIn(SECRET, str(exc.exception))
                self.assertIn("202612141122334455abcd", str(exc.exception))
                submit.assert_called_once()
        self.http.assert_not_called()

    def test_asset_artwork_is_one_confirmed_image_and_requires_explicit_adoption(self):
        project = self.client.post("/studio/projects", json={"title": "独立素材"}).json()
        path = "/studio/projects/" + project["id"]
        saved = self.client.post(path + "/assets", json={"revision": 0, "card": {
            "name": "青瓷壶", "kind": "object", "description": "浅青色，短嘴，玉白壶钮",
            "scene_indexes": [2], "locked": True,
        }}).json()
        card = saved["assets"][0]
        order = {"revision": saved["revision"], "card_id": card["id"], "view": "正面特写"}
        preview_path, run_path = path + "/asset-image/preview", path + "/asset-image/run"
        offline = self.client.post(preview_path, json=order).json()
        self.assertEqual((offline["images"], offline["videos"], offline["confirmation"]), (1, 0, ""))
        self.assertIn("浅青色", offline["prompt"])
        self.assertIn("正面特写", offline["prompt"])
        self.assertEqual(self.client.post(run_path, json=order).status_code, 422)
        self.save({"image_limit": 1}, keys={"volcengine": SECRET})
        self.assertEqual(self.client.post(preview_path, json=order, headers={"x-studio-local":"wrong"}).status_code, 403)
        preview = self.client.post(preview_path, json=order).json()
        self.assertTrue(preview["confirmation"])
        headers = {"x-studio-confirm": preview["confirmation"]}
        self.assertEqual(self.client.post(run_path, json=order).status_code, 422)
        self.assertEqual(self.client.post(run_path, json={**order, "view": "背面"}, headers=headers).status_code, 422)
        self.save({"image_limit": 1})
        self.assertEqual(self.client.post(run_path, json=order, headers=headers).status_code, 422)
        headers["x-studio-confirm"] = self.client.post(preview_path, json=order).json()["confirmation"]
        with patch("requests.post") as submit:
            submit.return_value.status_code = 200
            submit.return_value.json.return_value = {"data": [{"b64_json":
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="}]}
            response = self.client.post(run_path, json=order, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.client.post(run_path, json=order, headers=headers).status_code, 409)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["artwork"]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state["artwork"]["status"], "success", state["artwork"]["detail"])
            submit.assert_called_once()
            self.assertTrue(submit.call_args.args[0].endswith("/images/generations"))
            payload = submit.call_args.kwargs["json"]
            self.assertEqual(payload["prompt"], preview["prompt"])
            self.assertEqual(payload["sequential_image_generation"], "disabled")
        self.assertEqual(saved["assets"], state["assets"])
        self.assertFalse(state["outputs"])
        self.assertNotIn(SECRET, str(state))
        candidate, = state["artwork_candidates"]
        ref = {"key": candidate["key"], "view": candidate["view"]}
        self.assertEqual(self.client.get(path + "/images/" + ref["key"]).status_code, 200)
        draft = {k: v for k, v in card.items() if k not in {"version", "character_id", "look_id"}}
        adopted = self.client.post(path + "/assets", json={"revision": state["revision"],
                                                           "card": {**draft, "references": [ref]}}).json()
        self.assertEqual(adopted["assets"][0]["references"], [ref])
        self.assertEqual(adopted["assets"][0]["version"], 2)
        self.assertEqual(self.client.post(preview_path, json={**order, "revision": adopted["revision"]}).json()["input_count"], 1)
        self.save({"image_limit": 2})
        with patch.dict(os.environ, {"STUDIO_SESSION_MAX_IMAGES": "2"}):
            pair = self.client.post(path + "/chat", json={"revision": adopted["revision"],
                                                            "message": "只做第1镜首尾帧"}).json()["plan"]
            estimate = self.client.post(path + "/preview", json={**pair, "real_images": True}).json()
            self.assertEqual(estimate["images"], 2)
            self.assertEqual(estimate["budgets"]["session"]["used"]["images"], 1)
            self.assertIn("上限 2", str(estimate["errors"]))
            self.assertFalse(estimate["confirmation"])
        with patch.dict(os.environ, {"STUDIO_SESSION_MAX_IMAGES": "1"}):
            preview = self.client.post(preview_path, json={**order, "revision": adopted["revision"]}).json()
            self.assertIn("上限 1", str(preview["errors"]))
            self.assertFalse(preview["confirmation"])
        self.http.assert_not_called()

    def test_artwork_at_checkpoint_spends_parent_budget_and_cannot_be_charged_twice_on_recovery(self):
        import base64
        from services.studio_runtime import current_operation

        self.save({"image_limit": 2}, keys={"volcengine": SECRET})
        project = self.client.post("/studio/projects", json={
            "title": "暂停制作，补一张基准图", "settings": {"scene_count": 1, "duration_seconds": 5},
        }).json()
        path = "/studio/projects/" + project["id"]

        def post(endpoint, data, token=""):
            response = self.client.post(path + endpoint, json=data, headers={"x-studio-confirm": token})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def wait(key, expected):
            for _ in range(250):
                state = self.client.get(path).json()
                if state[key]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state[key]["status"], expected, state[key]["detail"])
            return state

        initial = post("/assets", dict(revision=0, card=dict(kind="object", name="茶壶", locked=True)))
        card = initial["assets"][0]["id"]
        plan = post("/chat", dict(revision=initial["revision"], message="只做第一镜首尾帧",
                                  goal_limits=dict(images=2, videos=0)))["plan"]
        post("/run", dict(plan, pause_after="storyboard", real_images=True))
        paused = wait("run", "paused")
        goal = paused["director_task"]["id"]
        image = dict(revision=paused["revision"], card_id=card, view="正面")
        quote = post("/asset-image/preview", image)
        self.assertEqual(quote["task_budget"]["limits"], dict(images=2, videos=0))
        self.assertEqual(quote["task_budget"]["used"]["images"], 0)
        self.assertTrue(quote["confirmation"])
        video = post("/asset-video/preview", dict(revision=paused["revision"], card_ids=[card],
                                                  action="放下茶壶", duration=5))
        self.assertIn("导演任务视频段数上限 0", str(video["errors"]))
        self.assertFalse(video["confirmation"])

        # The fixture only records an already uploaded file, without creating any media.
        key = self.client.post(path + "/images", files={"file": ("fixture.png", base64.b64decode(PIXEL),
                                                                 "image/png")}).json()["key"]
        def interrupted(*args):
            operation = current_operation()
            operation.before_send("image", 1)
            operation.saved("studio-reference://" + key)
            raise ValueError("写入候选前中断")

        with patch("harness.studio.generate_artwork", side_effect=interrupted) as provider:
            post("/asset-image/run", image, quote["confirmation"])
            failed = wait("artwork", "failed")
            provider.assert_called_once()
        receipts = self.client.get(path + "/usage").json()
        item, = receipts["operations"]
        self.assertEqual((item["goal"], item["status"]), (goal, "stored"))
        self.assertNotEqual(item["job"], paused["run"]["id"])
        self.assertEqual(receipts["budgets"]["goal"]["used"]["images"], 1)
        recovered = post("/operations/" + item["id"] + "/reconcile", dict(revision=failed["revision"], action="recover"))
        self.assertEqual(recovered["director_task"], paused["director_task"])
        self.assertEqual(recovered["run"], paused["run"])
        self.assertEqual(recovered["artwork_candidates"][0]["key"], key)
        remaining = post("/resume-preview", dict(revision=recovered["revision"]))
        self.assertEqual(remaining["budgets"]["goal"]["used"]["images"], 1)
        self.assertEqual(remaining["images"], 2)
        self.assertIn("导演任务图片张数上限 2", str(remaining["errors"]))
        self.assertFalse(remaining["confirmation"])
        allowed = post("/asset-image/preview", dict(image, revision=recovered["revision"]))
        self.assertTrue(allowed["confirmation"])
        restored = post("/restore/" + str(paused["revision"]), dict(revision=recovered["revision"]))
        independent = post("/asset-image/preview", dict(image, revision=restored["revision"]))
        self.assertNotIn("task_budget", independent)
        self.assertEqual(self.client.get(path + "/usage").json()["budgets"]["project"]["used"]["images"], 1)
        self.http.assert_not_called()

    def test_turnaround_sends_signed_guide_images_in_preview_order_without_adopting_them(self):
        import base64
        import zlib

        project = self.client.post("/studio/projects", json={"title": "三张设计参考"}).json()
        path = "/studio/projects/" + project["id"]
        self.save({"image_model": SEEDREAM_55, "image_limit": 1}, keys={"volcengine": SECRET})
        raw = base64.b64decode(PIXEL)
        files, keys = [], []
        for i in range(11):
            chunk = b"tEXtType\0" + str(i).encode()
            packet = (len(chunk) - 4).to_bytes(4) + chunk + zlib.crc32(chunk).to_bytes(4)
            image = raw[:-12] + packet + raw[-12:]
            files.append("data:image/png;base64," + base64.b64encode(image).decode())
            uploaded = self.client.post(path + "/images", files={"file": ("image.png", image, "image/png")})
            keys.append(uploaded.json()["key"])
        parts = ["脸型", "服装", "体型"]
        guides = [dict(key=key, parts=[parts[i % 3]]) for i, key in enumerate(keys)]
        card = dict(kind="role", name="青禾", match_mode="auto")
        many = self.client.post(path + "/assets", json=dict(revision=0, card=card, guides=guides)).json()
        card["id"] = many["assets"][0]["id"]
        preview, dispatch = path + "/asset-image/preview", path + "/asset-image/run"
        data = dict(revision=many["revision"], card_id=card["id"], view="三视图")
        blocked = self.client.post(preview, json=data)
        self.assertEqual(blocked.status_code, 422)
        self.assertIn("10 张", blocked.json()["detail"])
        saved = self.client.post(path + "/assets", json=dict(revision=data["revision"], card=card, guides=guides[:3])).json()
        data["revision"] = saved["revision"]
        old = self.client.post(preview, json=data).json()
        self.assertEqual(old["references"], keys[:3])
        self.assertEqual((old["images"], old["videos"], old["input_count"]), (1, 0, 3))
        self.assertEqual(self.client.get(path).json(), saved)
        modified = [dict(guides[2], note="按七头身设计"), guides[0], guides[1]]
        changed = self.client.post(path + "/assets", json=dict(revision=data["revision"], card=card, guides=modified)).json()
        self.assertEqual(changed["assets"], saved["assets"])
        data["revision"] = changed["revision"]
        retry = self.client.post(dispatch, json=data, headers={"x-studio-confirm": old["confirmation"]})
        self.assertEqual(retry.status_code, 422)
        self.assertIn("重新预览", retry.json()["detail"])
        current = self.client.post(preview, json=data).json()
        self.assertIn("图片1仅参考体型", current["prompt"])
        self.assertIn("按七头身设计", current["prompt"])
        self.assertIn("图片2仅参考脸型", current["prompt"])
        self.assertIn("图片3仅参考服装", current["prompt"])
        self.assertEqual(current["references"], [keys[2], keys[0], keys[1]])
        with patch("requests.post") as send:
            send.return_value.status_code = 200
            send.return_value.json.return_value = {"data": [{"b64_json": PIXEL}]}
            response = self.client.post(dispatch, json=data, headers={"x-studio-confirm": current["confirmation"]})
            self.assertEqual(response.status_code, 200, response.text)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["artwork"]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state["artwork"]["status"], "success", state["artwork"]["detail"])
            send.assert_called_once()
            payload = send.call_args.kwargs["json"]
            self.assertEqual(payload["image"], [files[2], files[0], files[1]])
            self.assertEqual(payload["prompt"], current["prompt"])
            self.assertEqual(payload["size"], "2816x1584")
            self.assertNotIn("sequential_image_generation", payload)
        candidate, = state["artwork_candidates"]
        self.assertEqual(candidate["inputs"], current["inputs"])
        self.assertEqual(candidate["references"], current["references"])
        self.assertEqual(state["assets"], changed["assets"])
        self.assertFalse(state["assets"][0]["references"])
        self.assertNotIn("data:image", str(state))
        self.assertNotIn(SECRET, str(state))
        self.http.assert_not_called()

    def test_library_clip_preview_is_read_only_deduplicated_and_scoped_to_one_approved_order(self):
        from services.studio_assets import save_image
        import base64

        project = self.client.post("/studio/projects", json={"title": "素材直接创作"}).json()
        path = "/studio/projects/" + project["id"]
        pixel = save_image(self.root, project["id"], base64.b64decode(PIXEL))["key"]
        for kind, name, view in [("role", "青禾", "三视图"), ("scene", "林宅", "庭院全景")]:
            project = self.client.post(path + "/assets", json={
                "revision": project["revision"], "card": {
                    "name": name, "kind": kind, "locked": True, "match_mode": "auto",
                    "references": [dict(key=pixel, view=view)],
                },
            }).json()
        ids = [c["id"] for c in project["assets"]]
        data = dict(card_ids=ids, duration=6, action="两人在林宅相遇", revision=project["revision"])
        preview = path + "/asset-video/preview"
        run = path + "/asset-video/run"
        with patch("services.asset_video.get_settings", return_value=AppSettings()), \
             patch("harness.studio.generate_clip", side_effect=AssertionError("视频生成禁止执行")) as dispatch:
            estimate = self.client.post(preview, json=data).json()
            self.assertEqual(estimate["confirmation"], "")
            self.assertIn("真实视频已关闭", str(estimate["errors"]))
            self.assertEqual(self.client.post(run, json=data).status_code, 422)
            self.save({"video_limit": 1, "video_model": "doubao-seedance-1-5-pro-251215"}, keys={"volcengine": SECRET})
            error = self.client.post(preview, json=data).json()
            self.assertIn("多图参考", str(error["errors"]))
            self.assertFalse(error["confirmation"])
            prefs = {"video_model": "doubao-seedance-2-0-fixture", "video_limit": 1}
            self.save(prefs)
            estimate = self.client.post(preview, json=data).json()
            self.assertEqual(estimate["errors"], [])
            self.assertEqual(estimate["references"], [pixel])
            self.assertEqual((estimate["images"], estimate["videos"]), (0, 1))
            self.assertEqual(estimate["prompt"].count("图片1"), 2)
            self.assertIn("庭院全景", estimate["prompt"])
            self.assertTrue(estimate["mute"])
            self.assertNotIn(SECRET, str(estimate))
            self.assertEqual(self.client.post(preview, json=data, headers={"x-studio-local":"bad"}).status_code, 403)
            self.assertEqual(self.client.post(run, json=data).status_code, 422)
            headers = {"x-studio-confirm": estimate["confirmation"]}
            self.assertTrue(estimate["confirmation"])
            for change in ({"card_ids": ids[::-1]}, {"duration": 8}, {"action": "修改"}, {"duration": 20},
                           {"card_ids": [ids[0]]}, {"card_ids": [ids[0], ids[0]]}, {"model": "changed"}):
                self.assertEqual(self.client.post(run, json={**data, **change}, headers=headers).status_code, 422)
            self.save(prefs)
            self.assertEqual(self.client.post(run, json=data, headers=headers).status_code, 422)
            self.assertEqual(self.client.get(path).json(), project)
            dispatch.assert_not_called()
        self.http.assert_not_called()

    def test_turnaround_uses_one_landscape_sheet_and_validates_its_card_kind(self):
        project = self.client.post("/studio/projects", json={"title": "定妆"}).json()
        path = "/studio/projects/" + project["id"]
        for kind, name in [("role", "阿禾"), ("scene", "小院")]:
            project = self.client.post(path + "/assets", json={
                "revision": project["revision"], "card": {"kind": kind, "name": name},
            }).json()
        role, home = project["assets"]
        data = dict(revision=project["revision"], card_id=role["id"], view="三视图")
        preview = path + "/asset-image/preview"
        estimate = self.client.post(preview, json=data).json()
        self.assertEqual((estimate["ratio"], estimate["images"], estimate["videos"]), ("16:9", 1, 0))
        self.assertIn("同一角色", estimate["prompt"])
        self.assertIn("正面、左侧面和背面", estimate["prompt"])
        self.assertFalse(estimate["confirmation"])
        self.assertEqual(self.client.post(preview, json={**data, "card_id": home["id"]}).status_code, 422)
        self.assertEqual(self.client.get(path).json(), project)
        self.http.assert_not_called()

    def test_one_image_limit_allows_a_single_tail_for_an_imported_first(self):
        import base64
        self.save({"image_limit": 1}, keys={"volcengine": SECRET})
        project = self.client.post("/studio/projects", json={"title": "补尾帧"}).json()
        path = "/studio/projects/" + project["id"]
        plan = self.client.post(path + "/chat", json={"revision": 0, "message": "先做分镜"}).json()["plan"]
        self.client.post(path + "/run", json=plan).raise_for_status()
        for _ in range(200):
            state = self.client.get(path).json()
            if state["run"]["status"] != "running":
                break
            time.sleep(.02)
        self.assertEqual(state["run"]["status"], "success")
        encoded = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="
        uploaded = self.client.post(path + "/images", files={"file": ("first.png", base64.b64decode(encoded), "image/png")})
        key = uploaded.json()["key"]
        first = self.client.post(path + "/frames", json={"revision": state["revision"], "scene_index": 2,
                                                       "first": key}).json()
        estimate = self.client.post(path + "/chat", json={"revision": first["revision"],
                                                         "message": "只给第2镜补尾帧"}).json()
        plan = {**estimate["plan"], "real_images": True}
        signed = self.client.post(path + "/preview", json=plan).json()
        self.assertEqual(signed["errors"], [])
        self.assertEqual((signed["images"], signed["videos"]), (1, 0))
        from services.studio_assets import reference_path
        from services.studio_generation import image_input
        original = base64.b64decode(encoded)
        local = reference_path(self.root, project["id"], key)
        local.write_bytes(original[:-1] + b"x")
        rejected = self.client.post(path + "/preview", json=plan).json()
        self.assertFalse(rejected["confirmation"])
        self.assertIn("校验值不符", str(rejected["errors"]))
        with self.assertRaisesRegex(ValueError, "校验值不符"):
            image_input(self.root, project["id"], "studio-reference://" + key)
        denied = self.client.post(path + "/run", json=plan, headers={"x-studio-confirm": signed["confirmation"]})
        self.assertEqual(denied.status_code, 422)
        self.assertFalse(self.client.get(path + "/usage").json()["operations"])
        repair = self.client.post(path + "/images", files={"file": ("first.png", original, "image/png")})
        self.assertEqual(repair.json()["key"], key)
        self.assertEqual(local.read_bytes(), original)
        with patch("requests.post") as submit:
            submit.return_value.status_code = 200
            submit.return_value.json.return_value = {"data": [{"b64_json": encoded}]}
            result = self.client.post(path + "/run", json=plan, headers={"x-studio-confirm": signed["confirmation"]})
            self.assertEqual(result.status_code, 200, result.text)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["run"]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state["run"]["status"], "success", state["run"]["detail"])
            submit.assert_called_once()
            payload = submit.call_args.kwargs["json"]
            self.assertIn("尾帧状态", payload["prompt"])
            self.assertEqual(payload["image"], ["data:image/png;base64," + encoded])
            self.assertEqual(payload["sequential_image_generation"], "disabled")
        frames, = state["outputs"]["generate_ref_images"]
        self.assertEqual(frames["first_frame_url"], "studio-reference://" + key)
        self.assertTrue(frames["generation_metadata"]["reused_first"])
        self.assertIn("真实产物 1 张图、0 段视频", state["run"]["detail"])
        self.http.assert_not_called()

    def test_text_fallback_uses_configured_profile_without_sdk(self):
        from services.llm import get_llm_service
        self.save({"text_enabled":True,"text_model":"test-model"},keys={"volcengine":SECRET})
        result = Mock(status_code=200)
        result.json.return_value={"output":[{"content":[{"type":"output_text","text":"示例文本"}]}]}
        with (patch("services.llm_providers.volcengine_provider._load_ark_client_class",side_effect=ImportError),
              patch("requests.post",return_value=result) as request, text_profile(True)):
            response=get_llm_service().invoke_raw(system_prompt="",user_prompt="test",purpose="director")
            self.assertEqual(response.text,"示例文本")
            self.assertEqual(request.call_args.kwargs["json"]["model"],"test-model")
            self.assertTrue(request.call_args.args[0].endswith("/responses"))
            self.assertFalse(request.call_args.kwargs["allow_redirects"])
        self.http.assert_not_called()

    def test_incomplete_image_pair_is_downloadable_and_not_retried(self):
        self.save({"image_limit": 2}, keys={"volcengine": SECRET})
        project = self.client.post("/studio/projects", json={
            "title": "单镜组图", "settings": {"ratio": "16:9", "scene_count": 1, "duration_seconds": 5},
        }).json()
        path = "/studio/projects/" + project["id"]
        preview = self.client.post(path + "/chat", json={"revision": 0, "message": "只做第一镜首尾帧"}).json()
        plan = {**preview["plan"], "real_images": True}
        signed = self.client.post(path + "/preview", json=plan).json()
        self.assertEqual(signed["images"], 2)
        with patch("requests.post") as submit:
            submit.return_value.status_code = 200
            submit.return_value.json.return_value = {"data": [{"b64_json":
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBAzR7Dk8AAAAASUVORK5CYII="}]}
            result = self.client.post(path + "/run", json=plan, headers={"x-studio-confirm": signed["confirmation"]})
            self.assertEqual(result.status_code, 200, result.text)
            for _ in range(200):
                state = self.client.get(path).json()
                if state["run"]["status"] != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state["run"]["status"], "failed")
            self.assertIn("未自动补图", state["run"]["detail"])
            submit.assert_called_once()
            payload = submit.call_args.kwargs["json"]
            self.assertEqual(payload["size"], "2560x1440")
            self.assertIn("16:9", payload["prompt"])
            self.assertNotIn("9:16", payload["prompt"])
            self.assertEqual(payload["sequential_image_generation_options"]["max_images"], 2)
            key = state["logs"][-1]["recovered_image"].removeprefix("studio-reference://")
            self.assertTrue(self.client.get(path + "/images/" + key).content.startswith(b"\x89PNG"))
            self.assertFalse(state["valid"].get("generate_ref_images"))
            self.assertEqual(self.client.post(path + "/resume", json={"revision": state["revision"]}).status_code, 422)
            ledger = self.client.get(path + "/usage").json()
            operation, = ledger["operations"]
            self.assertEqual(operation.get("partial_first"), key)
            route = path + "/operations/" + operation["id"] + "/reconcile"
            # The editor is allowed to finish a subtitle while accounting is
            # pending. The paid first frame still belongs to this same shot.
            shots = state["outputs"]["storyboard"]
            shots[0]["caption"] = "后来补上的字幕"
            edit = self.client.post(path + "/edit/storyboard", json=dict(revision=state["revision"], value=shots))
            self.assertEqual(edit.status_code, 200, edit.text)
            state = edit.json()
            self.assertTrue(state["run"]["edited"])
            refreshed, = self.client.get(path + "/usage").json()["operations"]
            self.assertEqual(refreshed.get("partial_first"), key)
            decision = dict(revision=state["revision"], action="charged", note="已核对模拟账单", keep_first=True)
            self.assertEqual(self.client.post(route, json=dict(decision, action="released")).status_code, 422)
            self.assertEqual(self.client.post(route, json=dict(decision, note="")).status_code, 422)
            receipt = self.client.post(route, json=decision)
            self.assertEqual(receipt.status_code, 200, receipt.text)
            kept = receipt.json()
            self.assertEqual(kept["run"]["status"], "paused")
            self.assertEqual(kept["director_task"]["id"], state["director_task"]["id"])
            self.assertFalse(kept["valid"].get("generate_ref_images"))
            self.assertEqual(kept["recovered_frames"][0]["keys"], [key])
            self.assertEqual(kept["review"]["pending_receipts"], [])
            resume = dict(revision=kept["revision"])
            with patch.dict(os.environ, {"STUDIO_SESSION_MAX_IMAGES": "2"}):
                capped = self.client.post(path + "/resume-preview", json=resume).json()
                self.assertEqual(capped["images"], 1)
                self.assertIn("上限 2", str(capped["errors"]))
                self.assertFalse(capped["confirmation"])
            remaining = self.client.post(path + "/resume-preview", json=resume).json()
            self.assertEqual(remaining["errors"], [])
            self.assertEqual(remaining["scopes"], {"generate_ref_images": [1]})
            self.assertEqual(remaining["frame_plan"]["1"]["reuse_first_url"], "studio-reference://" + key)
            self.assertEqual(remaining["frame_plan"]["1"]["recovered_from"], operation["id"])
            self.assertEqual((remaining["images"], remaining["videos"]), (1, 0))
            self.assertTrue(remaining["confirmation"])
            self.assertEqual(self.client.post(path + "/run", json=remaining["plan"],
                headers={"x-studio-confirm": signed["confirmation"]}).status_code, 422)
            self.assertEqual(self.client.post(path + "/resume", json=resume).status_code, 422)
            self.assertEqual(self.client.post(route, json=decision).status_code, 409)
            self.assertEqual(submit.call_count, 1)
            shots = kept["outputs"]["storyboard"]
            self.assertEqual(shots[0]["caption"], "后来补上的字幕")
            shots[0]["dialogue_or_voiceover"] = "来看看"
            edit = self.client.post(path + "/edit/storyboard", json=dict(resume, value=shots))
            self.assertEqual(edit.status_code, 200, edit.text)
            resume = dict(revision=edit.json()["revision"])
            still_one = self.client.post(path + "/resume-preview", json=resume).json()
            self.assertEqual(still_one["errors"], [])
            self.assertEqual(still_one["images"], 1)
            self.assertEqual(still_one["frame_plan"]["1"]["recovered_from"], operation["id"])
            shots[0]["description"] = "新的动作"
            edit = self.client.post(path + "/edit/storyboard", json=dict(resume, value=shots))
            self.assertEqual(edit.status_code, 200, edit.text)
            changed = self.client.post(path + "/resume-preview", json={"revision": edit.json()["revision"]}).json()
            self.assertFalse(changed.get("confirmation"))
            self.assertIn("首帧", str(changed))
            self.assertEqual(submit.call_count, 1)
        self.http.assert_not_called()

    def test_image_timeout_and_rejection_never_expose_raw_errors_or_resubmit(self):
        import requests
        self.save({"image_limit": 1}, keys={"volcengine": SECRET})
        for failure, message in ((requests.Timeout(SECRET), "可能已计费"), (None, "HTTP 401")):
            with (media_session(mock=False, studio=(self.root, "a" * 32, "1:1"), approved={"image": 1}),
                  patch("requests.post", side_effect=failure) as submit):
                submit.return_value.status_code = 401
                submit.return_value.text = SECRET
                with self.assertRaisesRegex(ValueError, message) as error:
                    MediaService().generate_reference_image(scene_index=1, prompt="demo", image_type="first_frame")
                self.assertNotIn(SECRET, str(error.exception))
                submit.assert_called_once()
                self.assertEqual(submit.call_args.kwargs["json"]["size"], "2048x2048")
        self.http.assert_not_called()

    @unittest.skipUnless(os.name=="nt","Windows user encryption")
    def test_encrypted_file_can_be_reopened_without_plaintext(self):
        vault=StudioVault(self.root / "local.dpapi")
        instance = ModelRack(vault)
        instance.save(Update(revision=instance.revision,preferences={"text_enabled":True},keys={"volcengine":SECRET}))
        self.assertNotIn(SECRET.encode(),vault.path.read_bytes())
        self.assertEqual(StudioVault(vault.path).read()["keys"]["volcengine"],SECRET)
        self.assertFalse(ModelRack(vault).status()["preferences"]["text_enabled"])
