"""Start with candidate footage. Drafting, previewing and accepting must be separate."""
from __future__ import annotations

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import test_studio_integration as fixtures
from services.project_media import media_path


class CandidateAssemblyTests(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    plan = fixtures.StudioIntegrationTests.plan
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        for target in ("requests.sessions.Session.request", "agents.director._suggest",
                       "services.project_media.render_local", "tools.production.voice_tracks"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("local preview only")))
            self.addCleanup(guard.assert_not_called)
        self.enterContext(patch("tools.production.check_clip", side_effect=fixtures.checked_fixture))
        state = self.store.get(self.initial["id"])
        state["asset_clips"] = []
        self.files = {}
        for name, seconds in [("车站.mp4", 3.25), ("列车.mp4", 5.5), ("海岸.mp4", 6.75)]:
            path = media_path(self.store.path.parent, state["id"], uuid4().hex + ".mp4")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            self.files[path] = SimpleNamespace(width=720, height=1280, duration=seconds, has_audio=True)
            state["asset_clips"].append(dict(clip_id=uuid4().hex, duration=seconds, ratio="9:16", action=name,
                video_url="studio-clip://" + path.name, items=[], source="local", sha256=hashlib.sha256(name.encode()).hexdigest()))
        self.ids = [r["clip_id"] for r in state["asset_clips"]]
        self.before = self.store.save(state, "本地候选")
        self.rev = self.before["revision"]
        self.probe = self.enterContext(patch("services.studio_choices.inspect_clip", side_effect=self.files.__getitem__))

    def chat(self, message, status=200, **options):
        return self.post("/chat", dict(revision=self.rev, message=message, **options), status)

    def draft(self, status=200, **options):
        return self.post("/asset-clips/assemble/preview", {"revision": self.rev, **options}, status)

    def confirm(self, draft, status=200, **changes):
        response = self.client.post(self.path + "/asset-clips/assemble",
            json={**draft["request"], **changes}, headers={"X-Studio-Confirm": draft["receipt"]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_chat_repeated_sources_exact_cuts_and_manifest_are_separate_confirmations(self):
        draft = self.chat("按第 2、1、2 段候选短片建分镜，每段取前 2.25 秒，淡入淡出，先看剪辑清单",
                          autonomous=True)["assembly"]
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        self.assertEqual(draft["delivery"]["deliverable"], "manifest")
        self.assertEqual((draft["duration"], draft["images"], draft["videos"]), (6.75, 0, 0))
        self.assertEqual(self.probe.call_count, 2)
        saved = self.confirm(draft)
        self.assertEqual(self.probe.call_count, 4)
        self.assertEqual(saved["revision"], self.rev + 1)
        self.assertIsNone(saved["run"])
        self.assertEqual(set(saved["outputs"]), {"storyboard", "video_generation"})
        self.assertEqual(saved["valid"]["storyboard"], [1, 2, 3])
        self.assertEqual(saved["valid"]["video_generation"], [1, 2, 3])
        self.assertEqual(saved["settings"]["audio_mode"], "source")
        self.assertEqual([s["title"] for s in saved["outputs"]["storyboard"]], ["列车", "车站", "列车"])
        self.assertTrue(all(not row["caption"] and not row["dialogue_or_voiceover"]
                            for row in saved["outputs"]["storyboard"]))
        takes = saved["outputs"]["video_generation"]
        self.assertEqual([r["asset_clip_id"] for r in takes], [self.ids[1], self.ids[0], self.ids[1]])
        cuts = saved["edit_decision"]["cuts"]
        self.assertTrue(all(c["duration"] == 2.25 and c["transition"] == "fade" for c in cuts))
        self.assertEqual(len(set(c["version_id"] for c in cuts)), 3)
        self.assertEqual([c["version_id"] for c in cuts], [r["version_id"] for r in takes])
        follow = self.post("/delivery-preview", {"revision": saved["revision"], "delivery": draft["delivery"]})
        self.assertFalse(follow["errors"])
        self.assertEqual(list(follow["scopes"]), self.nodes[8:13])
        self.assertFalse(follow["real_media"])
        self.post("/run", follow["plan"])
        result = self.wait_for_run()
        self.assertEqual(result["director_task"]["status"], "completed")
        self.assertTrue(result["outputs"]["video_integration"]["simulated"])
        self.assertEqual([r["end"] for r in result["outputs"]["timeline"]], [2.25, 4.5, 6.75])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.assertEqual(result["asset_clips"], self.before["asset_clips"])
        self.rev = result["revision"]
        self.draft(422)
        self.assertEqual(self.store.get(self.before["id"])["revision"], self.rev)

    def test_director_target_audio_gate_and_explicit_captions_survive_adjustment(self):
        draft = self.chat("用候选短片按导入顺序建分镜，粗剪到 8.375 秒，先人工审片，旁白先试听定版，再导出 720p MP4",
                          goal_limits={"videos": 0})["assembly"]
        self.assertEqual(draft["duration"], 8.375)
        self.assertEqual(draft["request"]["audio_mode"], "narration")
        self.assertTrue(draft["issues"])
        self.confirm(draft, 422)
        delivery = draft["delivery"]
        self.assertEqual(delivery["resolution"], "720p")
        self.assertTrue(delivery["require_review"] and delivery["require_voice_review"])
        self.assertEqual(delivery["limits"]["videos"], 0)
        first, second, third = draft["request"]["items"]
        selected = [dict(third, offset=.375, narration="海风", caption="抵达"), dict(first, title="启程")]
        adjusted = self.draft(items=selected, audio_mode="narration")
        self.assertFalse(adjusted["issues"])
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        saved = self.confirm(adjusted)
        self.assertEqual(saved["settings"]["scene_count"], 2)
        self.assertTrue(saved["settings"]["voiceover"])
        self.assertEqual(saved["edit_decision"]["cuts"][0]["clip_in"], .375)
        self.assertEqual(saved["outputs"]["storyboard"][0]["caption"], "抵达")
        self.assertEqual(saved["outputs"]["storyboard"][0]["dialogue_or_voiceover"], "海风")
        self.assertEqual(saved["outputs"]["storyboard"][1]["title"], "启程")
        preview = self.post("/delivery-preview", {"revision": saved["revision"], "delivery": delivery})
        self.assertTrue(preview["plan"]["local_speech"])
        self.assertEqual(preview["plan"]["goal_limits"]["videos"], 0)
        self.assertTrue(preview["goal"]["blockers"])
        self.assertFalse(preview["real_media"])
        self.assertFalse(set(preview["scopes"]).intersection(self.nodes[:8]))
        self.assertIsNone(self.store.get(self.before["id"])["run"])

    def test_draft_binds_exact_files_order_text_and_revision_without_partial_save(self):
        draft = self.draft()
        self.assertEqual(draft["duration"], 15.5)
        self.assertEqual([s["clip_id"] for s in draft["request"]["items"]], self.ids)
        items = draft["request"]["items"]
        self.post("/asset-clips/assemble", draft["request"], 409)
        self.confirm(draft, 409, items=items[::-1])
        self.confirm(draft, 409, items=[dict(items[0], caption="改过"), *items[1:]])
        self.confirm(draft, 409, audio_mode="silent")
        path = list(self.files)[2]
        data = path.read_bytes()
        path.write_bytes(bytes(len(data)))
        self.confirm(draft, 422)
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        path.write_bytes(data)
        self.store.save(self.before, "并发编辑")
        self.confirm(draft, 409)

    def test_invalid_scope_and_options_cannot_widen_or_discard_inputs(self):
        for message in ("按第 1、5 段候选短片建分镜", "用候选短片建分镜，每段取前 4 秒",
                        "用候选短片建分镜，粗剪到 2.5 秒", "用候选短片建分镜，粗剪到 20 秒",
                        "用候选短片建分镜，跳过第 2 段", "用候选短片建分镜，倒放",
                        "用候选短片建分镜，每段取前 2 秒，粗剪到 5 秒",
                        "用候选短片建分镜，先人工审片，再导出 MP4，不要导出"):
            self.chat(message, 422)
        for data in ({"items": []}, {"items": [{"clip_id": uuid4().hex}]},
                     {"items": [{"clip_id": self.ids[0], "offset": -1}]},
                     {"items": [{"clip_id": self.ids[0], "offset": True}]},
                     {"items": [{"clip_id": self.ids[1], "duration": 6}]},
                     {"items": [{"clip_id": self.ids[1], "narration": "不应丢失"}], "audio_mode": "silent"},
                     {"items": [{"clip_id": self.ids[1], "video_url": "studio-clip://other.mp4"}]}):
            self.draft(422, **data)
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        run = self.plan("全流程，在第5步后暂停", self.rev)
        self.post("/run", run["plan"])
        paused = self.wait_for_run("paused")
        self.rev = paused["revision"]
        self.draft(422)
        self.chat("用候选短片建分镜", 422)
        self.assertEqual(self.store.get(self.before["id"])["revision"], self.rev)

    def test_numbered_copy_only_follows_final_sequence_not_source_ids_or_quoted_commands(self):
        draft = self.chat("按第二、一、二段候选短片建分镜，第二镜标题“起点”，"
                          "第一镜旁白「海边，出发」，第三镜字幕“第 2 镜，自动生成视频！”，先看剪辑清单")["assembly"]
        first, second, third = draft["shots"]
        self.assertEqual(first["dialogue_or_voiceover"], "海边，出发")
        self.assertEqual(second["title"], "起点")
        self.assertEqual(third["caption"], "第 2 镜，自动生成视频！")
        self.assertFalse(third["dialogue_or_voiceover"])
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(draft["request"]["audio_mode"], "narration")
        self.assertEqual(draft["delivery"]["deliverable"], "manifest")
        self.assertFalse(draft["issues"])
        self.assertEqual(self.chat("用候选短片建分镜，保留原声，先看剪辑清单")["assembly"]["request"]["audio_mode"], "source")
        for extra in ("第 0 镜字幕“多余”", "第 4 镜标题“多余”", "第 2 镜旁白“台词”，保留原声",
                      "第 1 镜字幕“重复”，第 1 镜字幕“第二份”", "第一镜旁白“”"):
            self.chat("用候选短片建分镜，" + extra, 422)
        self.assertEqual(self.store.get(self.before["id"]), self.before)
        ready = self.confirm(draft)
        self.assertEqual(ready["outputs"]["storyboard"][2]["caption"], third["caption"])
        preview = self.plan("全流程，复用有效结果", ready["revision"])
        self.assertFalse(set(preview["scopes"]).intersection(self.nodes[:8]))

    def test_long_source_is_divided_without_losing_fractional_tail(self):
        self.files[next(iter(self.files))].duration = 125.125
        draft = self.draft(items=[{"clip_id": self.ids[0], "offset": .125}])
        items = draft["request"]["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(draft["duration"], 125)
        self.assertTrue(all(1 <= r["duration"] <= 60 for r in items))
        head = .125
        for item in items:
            self.assertAlmostEqual(head, item["offset"])
            head += item["duration"]
        self.assertAlmostEqual(head, 125.125)
        saved = self.confirm(draft)
        self.assertEqual(saved["settings"]["duration_seconds"], sum(s["duration"] for s in saved["outputs"]["storyboard"]))
        self.assertEqual([c["duration"] for c in saved["edit_decision"]["cuts"]], [r["duration"] for r in items])
