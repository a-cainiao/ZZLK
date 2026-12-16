"""Offline API checks for one-shot design suggestions, provenance and billing boundaries."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

TOKEN = "in-memory-test-credential"
LOCAL = "test-local-proxy"
DESIGN = "/studio/project-design"


class ProjectDesignApiTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_DB": str(root / "startup.db"), "STUDIO_MEMORY_ONLY": "1", "STUDIO_LOCAL_SESSION": LOCAL,
            "STUDIO_ENABLE_LLM": "0", "STUDIO_ENABLE_REAL_MEDIA": "0", "PYTHON_DOTENV_DISABLED": "1",
        }))
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("network")))
        self.enterContext(patch("settings._load_env_files", side_effect=AssertionError("unexpected .env access")))
        from api import studio
        from harness.studio import Harness
        from services.studio_models import rack
        from services.studio_store import StudioStore
        from services.studio_vault import StudioVault

        self.enterContext(patch.object(rack, "vault", StudioVault(None)))
        self.enterContext(patch.object(rack, "revision", "offline-revision"))
        self.enterContext(patch.object(rack, "active", None))
        self.http = self.enterContext(patch("requests.post", side_effect=AssertionError("unexpected submission")))
        self.harness = Harness(StudioStore(root / "test.db"))
        self.addCleanup(self.harness._tools.shutdown)
        self.addCleanup(self.harness._workers.shutdown)
        self.enterContext(patch.object(studio, "studio", self.harness))
        self.enterContext(patch.object(self.harness, "start", side_effect=AssertionError("unexpected run")))
        app = FastAPI()
        app.include_router(studio.router)
        self.client = self.enterContext(TestClient(app, client=("127.0.0.1", 1234), headers={"x-studio-local": LOCAL}))
        self.revision = rack.revision

    def enable(self, provider="dashscope"):
        prefs = dict(text_provider=provider, text_enabled=True, text_model="fixture-model")
        result = self.client.post("/studio/models", json={
            "revision": self.revision, "preferences": prefs, "keys": {provider: TOKEN},
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.revision = result.json()["revision"]

    def design(self, body, status=200, **headers):
        response = self.client.post(DESIGN, json=body, headers={"x-studio-models": self.revision, **headers})
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn(TOKEN, response.text)
        return response.json()

    def respond(self, **body):
        self.http.side_effect = None
        self.http.return_value = Mock(status_code=200)
        self.http.return_value.json.return_value = body

    def test_typing_and_manual_changes_remain_local_even_with_an_active_model(self):
        self.enable()
        local = self.design({"user_request": "晨光中的茶杯", "requirements": "纯音乐，30 秒，横屏",
                             "overrides": {"ratio": "1:1", "audience": "品茶爱好者"}})
        self.assertEqual(local["models_revision"], self.revision)
        self.assertEqual(local["calls"], [])
        self.assertEqual(local["suggestion"], {})
        self.assertEqual(local["sources"], dict(ratio="manual", duration_seconds="text", scene_count="local",
                                                style="local", audience="manual", audio_mode="text"))
        self.assertEqual(local["values"]["scene_count"], 6)
        self.assertEqual(local["values"]["ratio"], "1:1")
        self.assertEqual(local["values"]["audio_mode"], "music")
        self.assertEqual(self.harness.store.projects(), [])
        self.http.assert_not_called()

    def test_fully_fixed_or_cached_design_skips_model_even_if_enabled(self):
        self.enable()
        request = dict(user_request="茶杯，30秒，横屏，仅背景音乐", use_llm=True)
        missing = dict(scene_count=6, style="微距逆光", audience="摄影爱好者")
        for key, source in (("overrides", "manual"), ("suggestion", "ai")):
            with self.subTest(key=key):
                result = self.design({**request, key: missing})
                self.assertEqual(result["calls"], [])
                self.assertEqual(result["values"], dict(missing, duration_seconds=30, ratio="16:9", audio_mode="music"))
                self.assertEqual(set(result["sources"].values()), {"text", source})
        self.http.assert_not_called()

    def test_one_text_call_preserves_fixed_fields_and_cached_edits_are_free(self):
        self.enable()
        suggestion = dict(duration_seconds=8, scene_count=5, audio_mode="narration",
                          style="青灰逆光，镜头缓推", audience="茶文化爱好者", ratio="9:16")
        self.respond(choices=[{"message": {"content": json.dumps(suggestion)}}],
                     usage={"prompt_tokens": 21, "completion_tokens": 17, "private": TOKEN})
        request = dict(user_request="茶叶舒展，30秒，横屏", requirements="只用背景音乐", overrides={"ratio": "1:1"})
        result = self.design({**request, "use_llm": True})
        self.http.assert_called_once()
        sent = self.http.call_args
        self.assertTrue(sent.args[0].endswith("/chat/completions"))
        self.assertFalse(sent.kwargs["allow_redirects"])
        self.assertEqual(sent.kwargs["headers"]["Authorization"], "Bearer " + TOKEN)
        payload = sent.kwargs["json"]
        self.assertEqual(payload["model"], "fixture-model")
        system, user = payload["messages"]
        self.assertEqual(system["role"], "system")
        self.assertIn("duration_seconds", system["content"])
        brief = json.loads(user["content"])
        self.assertEqual(brief["topic"], request["user_request"])
        self.assertEqual(brief["requirements"], request["requirements"])
        self.assertEqual(brief["fixed"], {"duration_seconds": 30, "ratio": "1:1", "audio_mode": "music"})
        self.assertEqual(result["models_revision"], self.revision)
        self.assertEqual(result["suggestion"], suggestion)
        self.assertEqual(result["values"], dict(suggestion, duration_seconds=30, ratio="1:1", audio_mode="music"))
        self.assertEqual(result["sources"], dict(duration_seconds="text", audio_mode="text", ratio="manual",
                                                 scene_count="ai", style="ai", audience="ai"))
        call, = result["calls"]
        self.assertEqual(call["purpose"], "项目参数规划")
        self.assertEqual((call["input_tokens"], call["output_tokens"], call["total_tokens"]), (21, 17, 38))
        self.assertGreaterEqual(call["elapsed_ms"], 0)
        self.assertFalse(self.harness.store.projects())

        edited = self.design({**request, "suggestion": result["suggestion"],
                              "overrides": {"ratio": "1:1", "scene_count": 6}})
        self.assertEqual(edited["calls"], [])
        self.assertEqual(edited["values"], dict(result["values"], scene_count=6))
        self.assertEqual(edited["sources"], dict(result["sources"], scene_count="manual"))
        self.http.assert_called_once()

    def test_ark_suggestion_and_design_sources_survive_save_and_revision_history(self):
        self.enable("volcengine")
        self.respond(output=[{"content": [{"type": "output_text", "text": '{"style":"暖色实拍"}'}]}],
                     usage={"input_tokens": 8, "output_tokens": 4})
        request = dict(user_request="晨雾里的茶园", requirements="横屏，只用背景音乐", overrides={"scene_count": 4})
        result = self.design({**request, "use_llm": True})
        sent = self.http.call_args
        self.assertTrue(sent.args[0].endswith("/responses"))
        self.assertEqual(sent.kwargs["json"]["input"][-1]["content"][0]["type"], "input_text")
        self.assertEqual(result["calls"][0]["total_tokens"], 12)
        self.assertEqual(set(result["sources"].values()), {"local", "text", "manual", "ai"})
        settings = {**result["values"], "user_request": request["user_request"], "requirements": request["requirements"],
                    "design_sources": result["sources"]}
        response = self.client.post("/studio/projects", json={"title": "茶园", "settings": settings})
        self.assertEqual(response.status_code, 200, response.text)
        project = response.json()
        self.assertFalse(project["settings"]["voiceover"])
        self.assertEqual(project["settings"]["design_sources"], result["sources"])
        self.assertEqual(project["outputs"], {})
        path = "/studio/projects/" + project["id"]
        sources = dict(result["sources"], style="manual")
        changed = self.client.post(path + "/settings", json={
            "revision": 0, "settings": {**settings, "design_sources": sources, "style": "水墨"},
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.client.get(path).json()["settings"]["design_sources"], sources)
        self.assertEqual(self.client.get(path + "/versions/0").json()["settings"]["design_sources"], result["sources"])
        self.assertNotIn(TOKEN, self.client.get(path).text)
        self.assertEqual(self.client.post(path + "/settings", json={
            "revision": 1, "settings": {**settings, "design_sources": {"style": "unknown"}},
        }).status_code, 422)
        chat = self.client.post(path + "/chat", json={"revision": 1, "message": "改为静音，先设计6个分镜，不生成视频"})
        self.assertEqual(chat.status_code, 200, chat.text)
        updated = chat.json()["plan"]["settings"]
        self.assertEqual((updated["scene_count"], updated["audio_mode"]), (6, "silent"))
        self.assertEqual(updated["design_sources"], dict(sources, scene_count="text", audio_mode="text"))
        self.http.assert_called_once()

    def test_disabled_stale_nonlocal_and_invalid_requests_never_submit(self):
        request = dict(user_request="茶杯", use_llm=True)
        self.design(request, 422)
        stale = self.revision
        self.enable()
        self.design(request, 409, **{"x-studio-models": stale})
        self.design(request, 403, **{"x-studio-local": "wrong"})
        for data in ({"use_llm": 1}, {"use_llm": "yes"}, {"use_llm": "true"},
                     {"user_request": " "}, {"overrides": {"scene_count": True}}, {"real_images": True},
                     {"real_video": True}, {"overrides": {"duration_seconds": 3, "scene_count": 6}},
                     {"suggestion": {"nodes": ["video_generation"]}}):
            with self.subTest(data=data):
                self.design({**request, **data}, 422)
        self.http.assert_not_called()
        self.assertFalse(self.harness.store.projects())

    def test_bad_model_responses_do_not_retry_or_start_production(self):
        self.enable()
        request = dict(user_request="茶杯", use_llm=True)
        for raw, status in (("unparseable", 502), ('{"real_video": true}', 502),
                            ('{"scene_count": 61}', 502), (TOKEN, 422)):
            with self.subTest(raw=raw):
                self.http.reset_mock()
                self.respond(choices=[{"message": {"content": raw}}])
                self.design(request, status)
                self.http.assert_called_once()
        self.http.reset_mock()
        self.http.side_effect = requests.Timeout(TOKEN)
        self.design(request, 422)
        self.http.assert_called_once()
        self.assertEqual(self.design({"user_request": "茶杯"})["calls"], [])
        self.http.assert_called_once()
        self.assertFalse(self.harness.store.projects())
