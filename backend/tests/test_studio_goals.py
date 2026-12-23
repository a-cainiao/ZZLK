"""Director acceptance tests. Provider transport is disabled, even during recovery."""
from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import test_studio_integration as fixtures
from test_music_export import ffmpeg
from graphs.studio import DEPS, Settings
from services.project_media import media_path
from services.studio_runtime import Charge, Conflict, Operation
from services.studio_store import StudioStore


class DurableOperations(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"STUDIO_BUDGET_SESSION": "test-set", "STUDIO_SESSION_MAX_IMAGES": "2",
                                                 "STUDIO_SESSION_MAX_VIDEOS": "0"}))
        self.store = StudioStore(self.dir / "tasks.sqlite3")
        self.rt = self.store.runtime

    def test_cross_entry_atomic_reservation_restore_and_expiry(self):
        first = self.store.create("素材任务", Settings())
        other = self.store.create("单图测试", Settings())
        job = uuid4().hex
        first = self.store.save(first, "提交", dispatch=dict(job=job, charges=[Charge("asset_image", 0, "image", 1, {})]))
        op = Operation(self.rt, job, "asset_image", 0)
        op.before_send("image", 1)
        op.saved("studio-reference://" + "a" * 64 + ".png")
        with self.rt.ownership(job):
            self.store.save(first, "完成", completed=("asset_image", 0), finish=True)
        old = self.store.get(first["id"], 0)
        old["revision"] = 2
        self.store.save(old, "恢复到新版本")
        second = StudioStore(self.store.path)
        with self.assertRaisesRegex(ValueError, "上限 2"):
            second.save(other, "两张", dispatch=dict(job=uuid4().hex, charges=[Charge("generate_ref_images", 2, "image", 2, {})]))
        self.assertEqual(second.get(other["id"])["revision"], 0)
        self.assertTrue(self.rt.report(other["id"], [Charge("asset_video", 0, "video", 1, {})])["errors"])
        job = uuid4().hex
        other = second.save(other, "单图", dispatch=dict(job=job, charges=[Charge("generate_ref_images", 1, "image", 1, {})]))
        with self.assertRaises(Conflict):
            self.store.save(other, "其他进程抢写")
        self.assertTrue(self.rt.pause(other["id"]))
        self.assertTrue(second.runtime.interrupted(job))
        with self.assertRaisesRegex(ValueError, "已拦截"):
            Operation(self.rt, job, "generate_ref_images", 1).before_send("image", 1)
        with self.rt.db(write=True) as db:
            db.execute("UPDATE studio_leases SET expires=0 WHERE job=?", (job,))
        usage = self.rt.report(other["id"])
        self.assertEqual(usage["operations"][0]["status"], "released")
        self.assertEqual(usage["budgets"]["session"]["used"]["images"], 1)

    def test_concurrent_reservation_and_goal_text_calls(self):
        stores = [self.store, StudioStore(self.store.path)]
        states = [s.create("并发", Settings()) for s in stores]

        def send(n):
            try:
                stores[n].save(states[n], "预占", dispatch=dict(job=f"job-{n}", goal="shared",
                              ceilings={"text_requests":1}, charges=[Charge("generate_ref_images", 1, "image", 2, {})]))
                return n
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [n for n in pool.map(send, (0, 1)) if n is not None]
        self.assertEqual(len(winners), 1)
        job = f"job-{winners[0]}"
        Operation(self.rt, job, "storyboard", 1).before_text()
        with self.assertRaisesRegex(ValueError, "额度"):
            Operation(self.rt, job, "storyboard", 1).before_text()
        with self.rt.db(write=True) as db:
            self.rt.release(db, job)
        self.store.save(states[1-winners[0]], "继续", dispatch=dict(job="follow", goal="shared",
                        ceilings={"text_requests":1}, charges=[]))
        with self.assertRaisesRegex(ValueError, "额度"):
            Operation(self.rt, "follow", "brief", 0).before_text()

    def test_late_receipts_cannot_restart_work_or_overwrite_manual_reconciliation(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_SESSION_MAX_VIDEOS": "1"}))
        state = self.store.create("迟到的回执", Settings())
        project, job = state["id"], uuid4().hex
        spec = {"mode": "first_last_frame"}
        state = self.store.save(state, "预占", dispatch=dict(job=job, charges=[
            Charge("video_generation", 1, "video", 1, {}, 65),
            Charge("generate_ref_images", 2, "image", 2, spec),
        ]))
        clip = Operation(self.rt, job, "video_generation", 1)
        pair = Operation(self.rt, job, "generate_ref_images", 2)
        clip.before_send("video", 1)
        pair.before_send("image", 1)
        with self.rt.db(write=True) as db:
            db.execute("UPDATE studio_leases SET expires=0 WHERE job=?", (job,))
        rows = self.rt.report(project)["operations"]
        self.assertTrue(all(row["status"] == "unknown" for row in rows))
        original = next(row for row in rows if row["kind"] == "video")
        clip.received("late-receipt")
        with self.assertRaises(Conflict):
            clip.received("a-second-receipt")
        with self.assertRaises(Conflict):
            self.store.save(state, "过时的未计费判断", resolution=(
                original["id"], "released", "账单待同步", None, [], "unknown"))
        pair.saved("studio-reference://" + "a" * 64 + ".png")
        with self.assertRaises(ValueError):
            pair.before_send("image", 1)
        with self.assertRaises(Conflict):
            pair.saved("studio-reference://" + "b" * 64 + ".png")
        clip.saved("studio-clip://" + "a" * 32 + ".mp4", 61, clip_result={"sha256": "a" * 64})
        with self.rt.ownership(job), self.assertRaises(Conflict):
            self.store.save(state, "过期执行者尝试写项目")
        self.assertEqual(self.store.get(project)["revision"], state["revision"])
        report = self.rt.report(project)
        self.assertEqual(report["budgets"]["session"]["used"]["images"], 1)
        self.assertEqual(report["budgets"]["session"]["used"]["video_fen"], 61)
        rows = {r["scene"]: r for r in report["operations"]}
        self.assertEqual((rows[1]["external_id"], rows[1]["status"]), ("late-receipt", "stored"))
        self.assertEqual((rows[2]["status"], rows[2]["saved"]), ("unknown", 1))
        self.assertFalse(self.rt.active(project))

    def test_actual_cost_higher_than_estimate_stops_next_reserved_submission(self):
        from graphs.studio import Plan
        from harness.studio import goal_budget
        self.enterContext(patch.dict(os.environ, {"STUDIO_SESSION_MAX_VIDEOS": "2"}))
        s = self.store.create("仅账本核对", Settings())
        job = uuid4().hex
        charges = [Charge("video_generation", i, "video", 1, {}, 50) for i in (1, 2)]
        plan = Plan(revision=0, nodes=["video_generation"], settings=Settings(), real_video=True,
                    video_budget_fen=200, goal_limits={"video_fen": 150, "videos": 2})
        _, limits = goal_budget(s, plan, {"budget_fen": 100})
        self.assertEqual(limits, {"video_fen": 100, "videos": 2})
        checkpoint = {"run": {"id": job, "ceilings": limits}}
        resume = plan.model_copy(update={"resume_id": job})
        self.assertEqual(goal_budget(checkpoint, resume, {"budget_fen": 300}), (job, limits))
        self.assertEqual(goal_budget(checkpoint, resume, {"budget_fen": 90})[1]["video_fen"], 90)
        self.assertEqual(limits["video_fen"], 100)
        self.store.save(s, "两笔预占", dispatch=dict(job=job, charges=charges, ceilings=limits))
        with self.rt.ownership(job):
            first = Operation(self.rt, job, "video_generation", 1)
            first.before_send("video", 1)
            first.received("fixture-1")
            first.saved("studio-clip://" + "b" * 32 + ".mp4", actual=70)
            with self.assertRaisesRegex(ValueError, "累计预算"):
                Operation(self.rt, job, "video_generation", 2).before_send("video", 1)
        report = self.rt.report(s["id"])
        self.assertEqual(report["budgets"]["project"]["used"]["video_fen"], 70)
        self.assertEqual({r["scene"]: r["sent"] for r in report["operations"]}, {1: 1, 2: 0})

    def test_independent_processes_share_lease_caps_and_preview_signature(self):
        first = self.store.create("进程一", Settings())
        second = self.store.create("进程二", Settings())
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHON_DOTENV_DISABLED": "1", "STUDIO_MEMORY_ONLY": "1",
               "STUDIO_CONFIG_REVISION": "two-workers-1", "STUDIO_SHARED_SIGNING_KEY": secrets.token_hex(32),
               "MEDIA_PROVIDER": "mock", "LLM_PROVIDER": "mock", "STUDIO_ENABLE_REAL_MEDIA": "false",
               "TEST_DB": str(self.store.path), "FIRST": first["id"], "SECOND": second["id"]}
        env.pop("STUDIO_LOCAL_SESSION", None)
        shared = """
import json, os
from pathlib import Path
from graphs.studio import Plan, Settings
from services.studio_store import StudioStore
from services.studio_runtime import Charge, Conflict
from services.studio_generation import sign_preview, verify_signature
store = StudioStore(Path(os.environ['TEST_DB']))
first, second = os.environ['FIRST'], os.environ['SECOND']
plan = Plan(revision=0, nodes=['brief'], settings=Settings())
"""
        def process(code, **extra):
            result = subprocess.run([sys.executable, "-c", shared + code], cwd=Path(__file__).parents[1] / "src",
                                    env={**env, **extra}, check=True, capture_output=True,
                                    encoding="utf-8", timeout=40)
            return result.stdout.strip()

        signature = process("""
store.save(store.get(first), 'dispatch',
           dispatch=dict(job='worker1', charges=[Charge('asset_image', 0, 'image', 1, {})]))
print(sign_preview(second, plan))
""")
        result = process("""
verify_signature(second, plan, os.environ['TEST_RECEIPT'])
blocked = []
try:
    store.save(store.get(first), 'race')
except Conflict:
    blocked.append('lease')
try:
    store.save(store.get(second), 'dispatch',
               dispatch=dict(job='worker2', charges=[Charge('generate_ref_images', 2, 'image', 2, {})]))
except ValueError:
    blocked.append('budget')
print(json.dumps([blocked, store.runtime.pause(first)]))
""", TEST_RECEIPT=signature)
        self.assertEqual(json.loads(result), [["lease", "budget"], True])
        self.assertTrue(self.rt.interrupted("worker1"))
        self.assertEqual(self.store.get(second["id"])["revision"], 0)


class DirectorAcceptance(unittest.TestCase):
    post = fixtures.StudioIntegrationTests.post
    wait_for_run = fixtures.StudioIntegrationTests.wait_for_run
    plan = fixtures.StudioIntegrationTests.plan

    def setUp(self):
        fixtures.StudioIntegrationTests.setUp(self)
        from api import studio
        self.store = studio.studio.store
        self.root = self.store.path.parent
        self.project = self.initial["id"]
        self.network = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("offline")))
        self.addCleanup(self.network.assert_not_called)

    def submit(self, text, state=None):
        revision = (state or self.initial)["revision"]
        self.post("/run", self.plan(text, revision)["plan"])
        return self.wait_for_run()

    def file(self, suffix=".mp4", data=b"offline video fixture"):
        path = media_path(self.root, self.project, uuid4().hex + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_waiting_projects_cannot_starve_an_independent_resource(self):
        """Four directors waiting on local slots must leave speech workers available."""
        from api import studio
        from graphs.studio import Plan

        self.enterContext(patch.dict(os.environ, {"STUDIO_WORKERS_LOCAL": "1"}))
        s = self.submit("先做分镜")
        rt = self.store.runtime
        owner = self.store.create("占用本地资源", Settings())
        job = uuid4().hex
        self.store.save(owner, "占用中", dispatch=dict(job=job, charges=[]))
        projects = []
        for n in range(3):
            other = self.store.create(f"等待素材绑定 {n}", Settings.model_validate(s["settings"]))
            other.update(outputs=s["outputs"], valid=s["valid"])
            projects.append(self.store.save(other, "复用分镜"))
        try:
            with rt.slot(job, "local"):
                for item in projects:
                    studio.studio.start(item["id"], Plan(revision=item["revision"], settings=item["settings"],
                                                       nodes=["asset_binding"]))
                deadline = time.monotonic() + 4
                while not all(rt.report(item["id"])["queue"] for item in projects):
                    self.assertLess(time.monotonic(), deadline, "其他项目没有排队")
                    time.sleep(.03)
                self.post("/run", dict(revision=s["revision"], settings=s["settings"], goal={},
                                       nodes=["asset_binding", "voiceover", "subtitles"]))
                deadline = time.monotonic() + 3
                while not self.store.get(self.project)["valid"].get("voiceover"):
                    self.assertLess(time.monotonic(), deadline, "本地工具排队耗尽了其他资源的执行线程")
                    time.sleep(.03)
                self.assertEqual(self.store.get(self.project)["run"]["pending"], ["asset_binding", "subtitles"])
                for item in projects:
                    self.assertTrue(rt.pause(item["id"]))
        finally:
            with rt.db(write=True) as db:
                rt.release(db, job)
        result = self.wait_for_run()
        self.assertEqual(result["director_task"]["status"], "completed")
        self.assertFalse(rt.report(self.project)["queue"])

    def test_parallel_failure_does_not_keep_a_queued_sibling_alive(self):
        from tools.production import TOOLS

        self.enterContext(patch.dict(os.environ, {"STUDIO_WORKERS_SPEECH": "1"}))
        s = self.submit("先做分镜")
        rt = self.store.runtime
        job = uuid4().hex
        owner = self.store.create("占用声音", Settings())
        self.store.save(owner, "占用中", dispatch=dict(job=job, charges=[]))

        def fail_after_queue(task):
            deadline = time.monotonic() + 3
            while not any(r["resource"] == "speech" and not r["running"] for r in rt.report(self.project)["queue"]):
                if time.monotonic() > deadline:
                    raise ValueError("声音未排队")
                time.sleep(.02)
            raise ValueError("素材暂不可用")

        try:
            with rt.slot(job, "speech"), patch.dict(TOOLS, {"asset_binding": fail_after_queue}):
                self.post("/run", dict(revision=s["revision"], settings=s["settings"], goal={},
                                       nodes=["asset_binding", "voiceover", "subtitles"]))
                deadline = time.monotonic() + 4
                while rt.active(self.project):
                    self.assertLess(time.monotonic(), deadline, "已有失败，仍在等待被占用的声音资源")
                    time.sleep(.03)
                failed = self.wait_for_run("failed")
                self.assertIn("素材暂不可用", failed["run"]["detail"])
                self.assertFalse(rt.report(self.project)["queue"])
                self.assertNotIn("voiceover", failed["outputs"])
                self.assertEqual([d["status"] for d in failed["director_task"]["delegations"]], ["failed", "paused"])
                self.assertEqual([r["node"] for r in failed["retry_targets"]], ["asset_binding"])
        finally:
            with rt.db(write=True) as db:
                rt.release(db, job)
        resume = self.plan("继续", failed["revision"])
        self.assertEqual(set(resume["scopes"]), {"asset_binding", "voiceover", "subtitles"})
        self.post("/run", resume["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual([row["node"] for row in done["logs"]].count("voiceover"), 1)

    def test_pause_cancels_a_queued_tool_and_checkpoints_the_running_sibling(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_WORKERS_SPEECH": "1"}))
        s = self.submit("先做分镜")
        peer = StudioStore(self.store.path)
        owner = peer.create("占用语音资源", Settings())
        job = uuid4().hex
        peer.save(owner, "占用中", dispatch=dict(job=job, charges=[]))
        try:
            with peer.runtime.slot(job, "speech"):
                self.post("/run", dict(revision=s["revision"], settings=s["settings"], goal={},
                                       nodes=["asset_binding", "voiceover", "subtitles"]))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    queue = peer.runtime.report(self.project)["queue"]
                    if any(r["resource"] == "speech" and not r["running"] for r in queue):
                        sibling = self.store.get(self.project)
                        if sibling["valid"].get("asset_binding"):
                            break
                    time.sleep(.02)
                else:
                    self.fail("声音任务未排队或并行的素材绑定未写入")
                self.assertTrue(peer.runtime.pause(self.project))
                paused = self.wait_for_run("paused")
                self.assertNotIn("voiceover", paused["outputs"])
                self.assertEqual(paused["run"]["pending"], ["voiceover", "subtitles"])
                self.assertFalse(peer.runtime.report(self.project)["queue"])
                self.assertEqual([d["status"] for d in paused["director_task"]["delegations"]], ["success", "paused"])
        finally:
            with peer.runtime.db(write=True) as db:
                peer.runtime.release(db, job)
        next_plan = self.plan("继续未完成的执行", paused["revision"])
        self.assertEqual(next_plan["scopes"], {"voiceover": [1, 2, 3], "subtitles": [1, 2, 3]})
        self.post("/run", next_plan["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual([r["node"] for r in done["logs"]].count("voiceover"), 1)
        self.assertEqual(done["outputs"]["asset_binding"], paused["outputs"]["asset_binding"])

    def test_goal_repairs_only_wrong_subtitle_and_retains_free_debug_mode(self):
        from tools.production import TOOLS, subtitles
        calls = []
        def wrong(task):
            calls.append(task.indexes)
            rows = subtitles(task)
            if len(calls) == 1:
                rows[1]["start"] += .5
            return rows
        with patch.dict(TOOLS, subtitles=wrong):
            s = self.submit("自动完成整片")
        task = s["director_task"]
        self.assertEqual((task["deliverable"], task["status"], task["replans"]), ("manifest", "completed", 1))
        self.assertEqual(calls, [[1,2,3],[2]])
        self.assertEqual(task["findings"][0]["scope"], [2])
        self.assertTrue(all(d["tools"] == [d["node"]] and d["parent"] == task["id"] for d in task["delegations"]))
        self.assertEqual([(d["node"], d["scope"]) for d in task["delegations"] if d["round"] == 2],
                         [("subtitles", [2])])
        for row in task["delegations"]:
            attempt = task["attempts"][row["round"] - 1]
            self.assertEqual(attempt["run_id"], row["run_id"])
            self.assertLessEqual(set(row["scope"]), set(attempt["scopes"][row["node"]]))
        self.assertTrue(all(c["passed"] for c in task["checks"]))
        self.assertEqual(s["outputs"]["asset_management"]["acceptance"]["status"], "manifest")
        self.assertEqual(s["outputs"]["video_integration"]["format"], "剪辑清单")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=["subtitles"], scene_indexes=[3]))
        manual = self.wait_for_run()
        self.assertNotIn("director_task", manual)
        self.assertEqual(manual["logs"][-1]["scope"],[3])

    def test_director_checks_repeated_cut_versions_and_repairs_timeline_without_reproduction(self):
        from services.studio_edit import timeline_issue
        from tools.production import TOOLS, timeline
        s = self.submit("先到剪辑清单")
        proposal = self.post("/chat", dict(revision=s["revision"],
                             message="按第3、1、3镜的顺序剪辑，每段取前2秒，淡入淡出"))["edit_proposal"]
        s = self.post("/edit-decision", {k: proposal[k] for k in ("revision", "cuts", "mix")})
        calls = []
        def drift(task):
            tracks = timeline(task)
            if not calls:
                tracks[2]["voice_version"] = "outdated"
            calls.append(task.indexes)
            return tracks
        plan = dict(revision=s["revision"], settings=s["settings"], reuse_valid=True,
                    nodes=["timeline","video_integration"], goal={"deliverable":"manifest"})
        with patch.dict(TOOLS, timeline=drift):
            self.post("/run", plan)
            current = self.wait_for_run()
        self.assertEqual(calls, [[0], [0]])
        task = current["director_task"]
        self.assertEqual(task["replans"], 1)
        finding, = task["findings"]
        self.assertIn("第 3 段（第 3 镜）旁白", finding["detail"])
        self.assertIn("resolved", finding)
        self.assertEqual([d["node"] for d in task["delegations"]], ["timeline","timeline","video_integration"])
        self.assertEqual([d["round"] for d in task["delegations"]], [1, 2, 1])
        self.assertEqual(current["outputs"]["video_generation"], s["outputs"]["video_generation"])
        self.assertFalse(timeline_issue(current))
        track = current["outputs"]["timeline"][0]
        for field, unexpected in (("text", "旧字幕"), ("clip_in", 1), ("end", 1),
                                  ("scene_index", 1), ("transition", "cut"), ("file_status", "failed")):
            old = track[field]
            track[field] = unexpected
            self.assertTrue(timeline_issue(current), field)
            track[field] = old
        # A stale cached timeline must never hide behind a reusable manifest.
        broken = self.store.get(self.project)
        broken["outputs"]["timeline"][0]["text"] = "来自旧版的字幕"
        broken = self.store.save(broken, "过期的时间线")
        preview = self.post("/preview", dict(plan, revision=broken["revision"]))
        self.assertIn("字幕", preview["timeline_warning"])
        self.assertEqual(preview["scopes"], {"timeline":[0], "video_integration":[0]})
        self.assertFalse(preview["real_media"])

    def test_same_evidence_stops_and_does_not_export(self):
        from tools.production import TOOLS, subtitles
        def broken(task):
            rows = subtitles(task)
            for row in rows:
                row["end"] += 1
            return rows
        with patch.dict(TOOLS, subtitles=broken):
            self.post("/run", self.plan("先到剪辑清单")["plan"])
            s = self.wait_for_run("paused")
        self.assertEqual(s["director_task"]["replans"], 1)
        self.assertIn("自动修正已停止", s["run"]["detail"])
        self.assertNotIn("video_integration", s["outputs"])
        self.assertFalse(s["valid"]["subtitles"])
        self.assertIn("subtitles", s["run"]["pending"])
        resumed = self.post("/resume-preview", {"revision": s["revision"]})
        self.post("/run", {**resumed["plan"], "nodes": list(DEPS)}, status=409)
        self.post("/run", resumed["plan"])
        ok = self.wait_for_run()
        self.assertEqual(ok["director_task"]["id"], s["director_task"]["id"])
        self.assertEqual(ok["director_task"]["status"], "completed")
        task = ok["director_task"]
        self.assertEqual([d["round"] for d in task["delegations"] if d["node"] == "subtitles"], [1, 2, 3])
        self.assertEqual(task["attempts"][2]["revision"], s["revision"])

    def test_single_turn_brief_drives_delivery_scope_and_keeps_human_review_on_resume(self):
        message = "主题是海边书店，12秒，4个镜头，横屏，禁止生成图片和视频，自动导出MP4，先人工审片"
        proposal = self.plan(message)
        self.assertEqual(proposal["scopes"]["storyboard"], [1, 2, 3, 4])
        self.assertEqual(proposal["goal"]["forbidden"], ["generate_ref_images", "video_generation"])
        self.assertIn("4 段", proposal["plan"]["reply"])
        self.assertTrue(proposal["goal"]["require_review"])
        self.post("/run", proposal["plan"])
        waiting = self.wait_for_run("paused")
        settings, out = waiting["settings"], waiting["outputs"]
        self.assertIn("海边书店", settings["user_request"])
        self.assertNotIn("人工审片", settings["user_request"])
        self.assertEqual(settings["ratio"], "16:9")
        self.assertEqual(sum(row["duration"] for row in out["storyboard"]), 12)
        self.assertEqual(len(out["subtitles"]), 4)
        self.assertFalse({"generate_ref_images", "video_generation"} & out.keys())
        resume = self.plan("继续", waiting["revision"])
        self.assertEqual(resume["goal"]["deferred"]["quality_check"], [1, 2, 3, 4])
        self.assertTrue(resume["goal"]["require_review"])
        self.assertFalse(resume["scopes"])
        new = self.plan("不重拍，自动导出 MP4，不需要人工审片", waiting["revision"])
        self.assertFalse(new["goal"]["require_review"])
        self.assertIn("video_generation", new["goal"]["forbidden"])

    def test_manifest_with_gaps_never_fabricates_footage_or_qc_and_rechecks_import(self):
        request = "主题是雨巷，禁止生成图片和视频，先看剪辑清单"
        proposal = self.plan(request)
        self.assertEqual(proposal["goal"]["manifest_gaps"], [1, 2, 3])
        self.assertEqual((proposal["images"], proposal["videos"]), (0, 0))
        self.assertFalse({"generate_ref_images", "video_generation", "quality_check"} & proposal["scopes"].keys())
        self.post("/run", proposal["plan"])
        draft = self.wait_for_run()
        out = draft["outputs"]
        self.assertEqual(draft["director_task"]["status"], "completed")
        self.assertFalse({"generate_ref_images", "video_generation", "quality_check"} & out.keys())
        self.assertEqual(out["video_integration"]["missing_shots"], [1, 2, 3])
        self.assertEqual(out["video_integration"]["duration"], 15)
        self.assertTrue(all(t["source"] == "missing" for t in out["timeline"]))
        self.assertNotIn("video_key", out["video_integration"])
        self.assertEqual(draft["review"]["local_clips"], [])
        self.post("/preview", dict(proposal["plan"], revision=draft["revision"], export_mode="source",
                                   goal={"deliverable": "mp4", "allow_gaps": True}), status=422)
        movie = self.plan("自动导出 MP4", draft["revision"])
        self.assertIn("第 1、2、3 镜", str(movie["goal"]["blockers"]))
        self.assertFalse(movie["scopes"])
        self.post("/run", movie["plan"])
        waiting = self.wait_for_run("paused")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/2?revision={waiting['revision']}",
                                        files={"file": ("original.mp4", b"LOCAL")})
        self.assertEqual(response.status_code, 200, response.text)
        preview = self.plan("先给我看剪辑清单", response.json()["revision"])
        self.assertEqual(preview["return_to"], "本地 MP4")
        self.assertEqual(preview["scopes"], {"quality_check": [2], "timeline": [0], "video_integration":[0]})
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", preview["plan"])
            after = self.wait_for_run("paused")
        self.assertEqual(after["valid"]["quality_check"], [2])
        self.assertEqual(after["outputs"]["video_integration"]["missing_shots"], [1, 3])
        self.assertEqual([r["source"] for r in after["outputs"]["timeline"]], ["missing", "local", "missing"])
        self.assertEqual(after["director_task"]["id"], waiting["director_task"]["id"])
        again = self.plan("继续", after["revision"])
        self.assertFalse(again["scopes"])
        self.assertIn("第 1、3 镜", str(again["goal"]["blockers"]))
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_queued_visual_step_does_not_hold_up_sound_checkpoints_or_subtitles(self):
        """The first scheduled tool can be the slow one, including on a different worker."""
        self.enterContext(patch.dict(os.environ, {"STUDIO_WORKERS_LOCAL": "1"}))
        s = self.submit("先做分镜")
        peer = StudioStore(self.store.path)
        owner = peer.create("占用本地质检资源", Settings())
        job = uuid4().hex
        peer.save(owner, "占用中", dispatch=dict(job=job, charges=[]))
        try:
            with peer.runtime.slot(job, "local"):
                self.post("/run", dict(revision=s["revision"], settings=s["settings"], goal={},
                                       nodes=["asset_binding", "voiceover", "subtitles"]))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    state = self.store.get(self.project)
                    if state["valid"].get("voiceover") and "subtitles" in state["run"]["active"]:
                        break
                    time.sleep(.02)
                else:
                    self.fail("排队中的画面步骤阻塞了独立声音检查点或字幕调度")
                self.assertEqual(state["run"]["active"], ["asset_binding", "subtitles"])
                self.assertEqual(state["logs"][-1]["node"], "voiceover")
                self.assertTrue(peer.runtime.pause(self.project))
                paused = self.wait_for_run("paused")
                self.assertEqual(paused["run"]["pending"], ["asset_binding", "subtitles"])
                self.assertEqual([d["status"] for d in paused["director_task"]["delegations"]],
                                 ["paused", "success", "paused"])
                self.assertFalse(peer.runtime.report(self.project)["queue"])
        finally:
            with peer.runtime.db(write=True) as db:
                peer.runtime.release(db, job)
        plan = self.plan("继续未完成的执行", paused["revision"])
        self.assertEqual(set(plan["scopes"]), {"asset_binding", "subtitles"})
        self.post("/run", plan["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["outputs"]["voiceover"], paused["outputs"]["voiceover"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual([r["node"] for r in done["logs"]].count("voiceover"), 1)
        for log in done["logs"][-3:]:
            snapshot = self.client.get(self.path + "/trace/" + str(log["revision"])).json()
            self.assertEqual(snapshot["entry"], log)

    def test_forbid_video_missing_footage_waits_for_only_missing_shots(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1,2):
                r = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}",
                                     files={"file": ("original.mp4", b"LOCAL")})
                self.assertEqual(r.status_code, 200, r.text)
                s = r.json()
        preview = self.plan("禁止视频生成，自动导出 MP4", s["revision"])
        self.assertIn("第 3 镜", str(preview["goal"]["blockers"]))
        self.assertEqual(preview["scopes"]["quality_check"], [1,2])
        self.assertNotIn("video_generation", preview["plan"]["nodes"])
        self.assertIn("video_generation", preview["goal"]["forbidden"])
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", preview["plan"])
            paused = self.wait_for_run("paused")
        self.assertEqual(paused["director_task"]["status"], "waiting_input")
        checks = {r["label"]: r for r in paused["director_task"]["checks"]}
        self.assertEqual(checks["片段质检"]["missing"], [3])
        self.assertTrue(checks["字幕对齐"]["passed"])
        self.assertFalse(checks["成片合成"]["passed"])
        self.assertEqual(paused["valid"]["subtitles"],[1,2,3])
        self.assertNotIn("video_integration", paused["outputs"])
        with patch("services.project_media.inspect_clip", return_value=info):
            r = self.client.post(f"{self.path}/footage/3?revision={paused['revision']}",
                                 files={"file": ("original.mp4", b"LOCAL")})
        remaining = self.post("/resume-preview", {"revision": r.json()["revision"]})
        self.assertEqual(remaining["scopes"]["quality_check"],[3])
        self.assertFalse(remaining["goal"]["blockers"])
        self.assertFalse(remaining["errors"])
        self.assertNotIn("voiceover", remaining["scopes"])

    def test_human_review_only_covers_the_adopted_source_intervals(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=10, has_audio=True, video_index=0)
        with patch("services.project_media.inspect_clip", return_value=info):
            res = self.client.post(f"{self.path}/footage/1?revision={s['revision']}",
                                   files={"file": ("local.mp4", b"shot 1")})
        self.assertEqual(res.status_code, 200, res.text)
        s = res.json()
        version = s["outputs"]["video_generation"][0]["version_id"]
        def cut(state, *spans):
            return self.post("/edit-decision", dict(revision=state["revision"], cuts=[
                dict(scene_index=1, version_id=version, clip_in=start, duration=end-start) for start, end in spans]))
        def approve(state):
            return self.post("/review", dict(revision=state["revision"], target="video_generation",
                                             scene_index=1, verdict="approved"))
        with patch("services.studio_review.inspect_clip", return_value=info), patch("services.studio_review._inspect_range"):
            s = approve(cut(s, (3, 4), (1, 3), (3, 4)))
            self.assertEqual(s["reviews"][-1]["ranges"], [[1, 3], [3, 4]])
            trimmed = cut(s, (2, 4), (1, 2))
            self.assertFalse(trimmed["review"]["outdated_reviews"])
            self.assertFalse(self.plan("自动导出 MP4，先人工审片", trimmed["revision"])["goal"]["blockers"])
            expanded = cut(trimmed, (2, 4), (5, 7))
            self.assertEqual(expanded["review"]["outdated_reviews"], [1])
            self.assertEqual(expanded["review"]["review_ranges"]["1"], [[2, 4], [5, 7]])
            ask = self.post("/chat", dict(revision=expanded["revision"], message="哪些镜头要重审？"))["project"]
            self.assertIn("待重审 · 第 1 镜", ask["history"][-1]["content"])
            preview = self.plan("自动导出 MP4，先人工审片", ask["revision"])
            self.assertIn("人工审片通过第 1 镜", str(preview["goal"]["blockers"]))
            self.post("/run", preview["plan"])
            waiting = self.wait_for_run("paused")
            self.assertEqual(waiting["outputs"]["quality_check"][0]["visual_check"], "未检查画面")
            self.assertNotIn("video_integration", waiting["outputs"])
            s = approve(waiting)
            self.assertFalse(s["review"]["outdated_reviews"])
            rest = self.plan("继续", s["revision"])
            self.assertFalse(rest["goal"]["blockers"])
            self.assertEqual(rest["scopes"]["quality_check"], [1])
            self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_narration_checkpoint_waits_only_for_used_lines_and_preserves_the_approved_take(self):
        s = self.submit("先做分镜")
        shots = s["outputs"]["storyboard"]
        for row, line in zip(shots, ["第一句", "", "第三句"]):
            row["dialogue_or_voiceover"] = line
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2):
                res = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}",
                                       files={"file": ("local.mp4", b"media")})
                self.assertEqual(res.status_code, 200, res.text)
                s = res.json()
        cuts = [dict(scene_index=v["scene_index"], version_id=v["version_id"], clip_in=0, duration=5)
                for v in s["outputs"]["video_generation"]]
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=[*cuts, cuts[0]]))
        plan = self.plan("不重拍，旁白先试听定版再导出 MP4", s["revision"])["plan"]
        self.assertEqual(plan["export_mode"], "narration")
        self.assertTrue(plan["goal"]["require_voice_review"])
        self.post("/preview", dict(plan, local_speech=False), status=422)
        self.post("/preview", dict(plan, export_mode="source"), status=422)
        calls = []
        def voice(cues, path):
            calls.append(cues[0]["text"])
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x01\x00" * (5 * 22050))
        def feedback(state, verdict):
            return self.post("/review", dict(revision=state["revision"], target="voiceover", scene_index=1,
                                             verdict=verdict, note="核对听感"))
        with patch("services.project_media.synthesize_narration", side_effect=voice), \
                patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", plan)
            waiting = self.wait_for_run("paused")
            task_id = waiting["director_task"]["id"]
            self.assertEqual(calls, ["第一句"])
            self.assertEqual(waiting["review"]["narration_pending"], [1])
            self.assertEqual(waiting["valid"]["subtitles"], [1, 2])
            self.assertNotIn("timeline", waiting["outputs"])
            rejected = feedback(waiting, "rejected")
            rest = self.plan("继续", rejected["revision"])
            self.assertIn("第 1 镜旁白试听定版", str(rest["goal"]["blockers"]))
            self.assertFalse(rest["scopes"])
            self.post("/run", dict(rest["plan"], goal={"deliverable":"mp4"}), status=409)
            approved = feedback(rejected, "approved")
            rest = self.plan("继续", approved["revision"])
            self.assertFalse(rest["goal"]["blockers"])
            self.assertEqual(list(rest["scopes"]), ["timeline", "video_integration", "asset_management"])
            audio = media_path(self.root, self.project, approved["voice_approvals"]["1"]["audio"].split("//")[1])
            data = audio.read_bytes()
            audio.write_bytes(data[:-2] + b"xx")
            self.assertIn("第 1 镜旁白试听定版", str(self.plan("继续", approved["revision"])["goal"]["blockers"]))
            audio.write_bytes(data)
            # A text edit in the middle of a pending delivery cannot reuse the old WAV.
            debug = self.plan("第1镜旁白改为“新台词”", approved["revision"])
            self.post("/run", debug["plan"])
            changed = self.wait_for_run("paused")
            self.assertEqual(changed["director_task"]["id"], task_id)
            pending = self.plan("继续", changed["revision"])
            self.assertEqual(pending["scopes"]["voiceover"], [1])
            self.assertTrue(pending["plan"]["local_speech"])
            self.post("/run", pending["plan"])
            replaced = self.wait_for_run("paused")
            self.assertEqual(calls, ["第一句", "新台词"])
            self.assertEqual(replaced["review"]["narration_pending"], [1])
            self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_audition_validates_wav_and_reopens_only_a_missing_line(self):
        s = self.submit("先做分镜")
        def bad_audio(cues, path):
            path.write_bytes(b"invalid")
        with patch("services.project_media.synthesize_narration", side_effect=bad_audio):
            p = self.plan("为第1、2镜自动配音，不生成视频", s["revision"])
            self.assertEqual(p["goal"]["deliverable"], "audition")
            self.assertEqual(p["scopes"], {"voiceover": [1, 2]})
            self.post("/run", p["plan"])
            failed = self.wait_for_run("failed")
            self.assertIn("试听 WAV", failed["run"]["detail"])
            self.assertFalse(list((self.root / "footage" / self.project).glob("*.wav")))
            self.assertFalse(failed["valid"].get("voiceover"))
        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture) as synth:
            self.post("/run", self.plan("继续", failed["revision"])["plan"])
            ok = self.wait_for_run()
            self.assertEqual(synth.call_count, 2)
            self.assertEqual(ok["director_task"]["status"], "completed")
            first, second = ok["outputs"]["voiceover"]
            voice = media_path(self.root, self.project, second["audio_url"].split("//")[1])
            content = voice.read_bytes()
            voice.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
            changed = self.client.get(self.path).json()
            self.assertEqual(changed["review"]["missing_speech"], [2])
            self.assertEqual(changed["run"]["remaining"]["voiceover"], [2])
            self.assertEqual(self.client.get(f"{self.path}/media/{voice.name}").status_code, 409)
            voice.unlink()
            incomplete = self.client.get(self.path).json()
            self.assertEqual(incomplete["director_task"]["status"], "waiting_input")
            self.assertEqual(incomplete["run"]["remaining"]["voiceover"], [2])
            retry = self.plan("继续未完成的执行", ok["revision"])
            self.assertEqual(retry["scopes"], {"voiceover": [2]})
            self.post("/run", retry["plan"])
            restored = self.wait_for_run()
            self.assertEqual(synth.call_count, 3)
        self.assertEqual(restored["director_task"]["id"], ok["director_task"]["id"])
        self.assertEqual(restored["director_task"]["status"], "completed")
        self.assertEqual(restored["outputs"]["voiceover"][0], first)
        self.assertNotEqual(restored["outputs"]["voiceover"][1]["version_id"], second["version_id"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_single_recording_recovers_an_interrupted_audition_and_is_never_resynthesized(self):
        def wav(samples):
            data = io.BytesIO()
            with wave.open(data, "wb") as src:
                src.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                src.writeframes(samples)
            return data.getvalue()
        def upload(s, data, status=200):
            res = self.client.post(f"{self.path}/recordings/1?revision={s['revision']}",
                                   files={"file": ("line.wav", data)})
            self.assertEqual(res.status_code, status, res.text)
            return res.json()
        original = self.submit("先做分镜")
        shots = original["outputs"]["storyboard"]
        for row, text in zip(shots, ["欢迎", "", ""]):
            row["dialogue_or_voiceover"] = text
        original = self.post("/edit/storyboard", dict(revision=original["revision"], value=shots))
        p = self.plan("旁白先试听定版，再自动导出 MP4，不要重拍", original["revision"])
        with patch("services.project_media.synthesize_narration", side_effect=ValueError("语音包不可用")) as voice:
            self.post("/run", p["plan"])
            waiting = self.wait_for_run("failed")
            self.assertEqual(voice.call_count, 1)
            pcm = b"\x81\x1f" * 22050
            self.assertIn("超过", upload(waiting, wav(pcm * 6), 422)["detail"])
            self.assertIn("没有可听内容", upload(waiting, wav(b"\0" * 44100), 422)["detail"])
            self.assertIn("不完整", upload(waiting, wav(pcm)[:-10], 422)["detail"])
            self.assertEqual(self.store.get(self.project)["revision"], waiting["revision"])
            loaded = upload(waiting, wav(pcm))
            upload(waiting, wav(pcm), 409)
            self.assertEqual(loaded["outputs"]["storyboard"], shots)
            row, = loaded["outputs"]["voiceover"]
            self.assertEqual((row["source"], row["text"], row["recording_duration"]), ("recording", "欢迎", 1))
            with wave.open(str(media_path(self.root, self.project, row["audio_url"].split("//")[1]))) as audio:
                self.assertEqual(audio.readframes(22050), pcm)
                self.assertEqual(audio.readframes(4*22050), b"\0" * 8 * 22050)
            next_plan = self.plan("继续", loaded["revision"])
            self.assertEqual(next_plan["scopes"]["voiceover"], [2, 3])
            self.assertIn("第 1 镜旁白试听定版", str(next_plan["goal"]["blockers"]))
            self.post("/run", next_plan["plan"])
            ready = self.wait_for_run("paused")
            self.assertEqual(ready["director_task"]["id"], waiting["director_task"]["id"])
            self.assertEqual(voice.call_count, 1)
            self.assertEqual(ready["review"]["narration_pending"], [1])
            accepted = self.post("/review", dict(revision=ready["revision"], target="voiceover",
                                                 scene_index=1, verdict="approved"))
            self.assertFalse(accepted["review"]["narration_pending"])
            again = self.plan("继续", accepted["revision"])
            self.assertNotIn("定版", str(again["goal"]["blockers"]))
            self.assertNotIn("voiceover", again["scopes"])
            replacement = upload(accepted, wav(pcm * 2))
            self.assertEqual(replacement["review"]["narration_pending"], [1])
            self.assertNotIn("1", replacement["voice_approvals"])
            self.assertEqual(replacement["valid"]["subtitles"], [2, 3])
            ref = dict(scene_index=1, version_id=row["version_id"], revision=replacement["revision"])
            self.post("/voice-version", dict(ref, scene_index=2), status=422)
            self.post("/voice-version", dict(ref, revision=accepted["revision"]), status=409)
            restored = self.post("/voice-version", ref)
            self.assertEqual(restored["voice_approvals"], accepted["voice_approvals"])
            self.assertEqual(restored["director_task"]["id"], waiting["director_task"]["id"])
            self.assertEqual(restored["voice_versions"], [replacement["outputs"]["voiceover"][0]])
            self.assertEqual(restored["review"]["narration_pending"], [])
            self.assertNotIn("voiceover", self.plan("继续", restored["revision"])["scopes"])
            self.assertEqual(voice.call_count, 1)
            self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_audition_history_is_portable_and_cut_never_removes_a_nonzero_sample(self):
        from services.project_media import _voice_bed

        def upload(state, pcm):
            data = io.BytesIO()
            with wave.open(data, "wb") as wav:
                wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                wav.writeframes(pcm)
            res = self.client.post(f"{self.path}/recordings/1?revision={state['revision']}",
                                   files={"file": ("line.wav", data.getvalue())})
            self.assertEqual(res.status_code, 200, res.text)
            return res.json()

        s = self.submit("先做分镜")
        shots = s["outputs"]["storyboard"]
        shots[0]["dialogue_or_voiceover"] = "早"
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        pcm = b"\0\0" * 11025 + b"\x05\0" * 11025
        first = upload(s, pcm)
        s = self.post("/review", dict(revision=first["revision"], target="voiceover", scene_index=1, verdict="approved"))
        self.assertEqual(s["voice_approvals"]["1"]["content_seconds"], 1)
        s = upload(s, pcm * 2)
        self.assertEqual(s["outputs"]["voiceover"][0]["version_number"], 2)
        self.assertEqual(s["voice_versions"][0]["version_number"], 1)
        lock = dict(node="voiceover", scene_index=1)
        s = self.post("/lock", dict(lock, locked=True, revision=s["revision"]))
        rev = s["revision"]
        self.post("/voice-version", dict(revision=rev, scene_index=1,
                                          version_id=s["voice_versions"][0]["version_id"]), status=422)
        self.post("/preview", dict(revision=rev, settings=s["settings"], nodes=["voiceover"]), status=422)
        self.post("/settings", dict(revision=rev, settings=dict(s["settings"], audio_mode="silent",
                                                               voiceover=False)), status=422)
        self.post("/chat", dict(revision=rev, message="第1镜旁白改为“晚上见”"), status=422)
        self.assertEqual(self.store.get(self.project)["revision"], rev)
        caption = self.plan("第1镜字幕改为“清晨”，只保存", rev)
        updated = self.post("/run", caption["plan"])
        self.assertEqual(s["outputs"]["voiceover"], updated["outputs"]["voiceover"])
        self.assertEqual(updated["outputs"]["storyboard"][0]["caption"], "清晨")
        s = self.post("/lock", dict(lock, locked=False, revision=updated["revision"]))
        bundle = self.client.get(self.path + "/bundle?revision=" + str(s["revision"]))
        self.assertEqual(bundle.status_code, 200)
        clone = self.client.post("/studio/projects/import", files={"file": ("saved.zip", bundle.content)})
        self.assertEqual(clone.status_code, 200, clone.text)
        old = clone.json()["voice_versions"][0]
        ref = dict(version_id=old["version_id"], scene_index=1)
        copied = self.client.post("/studio/projects/" + clone.json()["id"] + "/voice-version",
                                  json=dict(ref, revision=clone.json()["revision"]))
        self.assertEqual(copied.status_code, 200, copied.text)
        self.assertEqual(copied.json()["outputs"]["voiceover"][0]["audio_url"], old["audio_url"])
        original = media_path(self.root, self.project, old["audio_url"].split("//")[1])
        body = original.read_bytes()
        original.write_bytes(body[:-2] + b"xx")
        self.assertIn("变化", self.post("/voice-version", dict(ref, revision=s["revision"]), status=422)["detail"])
        original.write_bytes(body)
        restored = self.post("/voice-version", dict(ref, revision=s["revision"]))
        cue = dict(scene_index=1, take=restored["voice_approvals"]["1"], text="早", audio=old["audio_url"])
        with patch("services.project_media.synthesize_narration", side_effect=AssertionError("must not resynthesize")):
            result = _voice_bed(self.root, self.project,
                                [dict(cue, start=0, end=1), dict(cue, start=1, end=2.5)], self.root / "bed.wav")
            with wave.open(str(result)) as wav:
                self.assertEqual(wav.readframes(55125), pcm * 2 + b"\0\0" * 11025)
            with self.assertRaisesRegex(ValueError, "第 1 镜裁切后"):
                _voice_bed(self.root, self.project, [dict(cue, start=0, end=22049/22050)], self.root / "short.wav")
        shots[0]["dialogue_or_voiceover"] = "台词已改变"
        next_state = self.post("/edit/storyboard", dict(revision=restored["revision"], value=shots))
        ref.update(revision=next_state["revision"], version_id=next_state["voice_versions"][0]["version_id"])
        self.assertIn("台词", self.post("/voice-version", ref, status=422)["detail"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_cached_manifest_missing_original_resumes_with_only_new_qc(self):
        s = self.submit("自动完成整片")
        preview = self.plan("禁止视频生成，自动导出 MP4", s["revision"])
        self.assertFalse(preview["scopes"])
        self.assertEqual(preview["goal"]["deferred"]["quality_check"], [1, 2, 3])
        waiting = self.post("/run", preview["plan"])
        self.assertEqual(waiting["director_task"]["status"], "waiting_input")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/2?revision={waiting['revision']}",
                                        files={"file": ("original.mp4", b"local")})
        self.assertEqual(response.status_code, 200, response.text)
        p = self.post("/resume-preview", {"revision": response.json()["revision"]})
        self.assertFalse(p["errors"])
        self.assertEqual(p["scopes"], {"quality_check": [2]})
        self.assertIn("第 1、3 镜", str(p["goal"]["blockers"]))
        self.post("/run", {**p["plan"], "goal_limits": {"videos": 5}}, status=409)
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", p["plan"])
            s = self.wait_for_run("paused")
        self.assertEqual(s["run"]["remaining"]["quality_check"], [1, 3])
        self.assertEqual(s["director_task"]["id"], waiting["director_task"]["id"])

    def test_frame_checkpoint_defers_the_whole_video_batch_and_accepts_only_current_files(self):
        from services.studio_assets import reference_path
        message = "自动完成整片，先确认参考帧再生成视频"
        p = self.plan(message)
        self.assertTrue(p["goal"]["require_frame_review"])
        self.assertEqual(p["goal"]["deferred"]["video_generation"], [1, 2, 3])
        self.assertEqual((p["videos"], p["video_plan"]["items"]), (0, []))
        self.assertIn("subtitles", p["scopes"])
        for key in ["video_generation", "quality_check", "timeline", "video_integration", "asset_management"]:
            self.assertNotIn(key, p["scopes"])
        self.post("/chat", dict(revision=0, message=message, autonomous=False), status=422)
        self.post("/run", p["plan"])
        waiting = self.wait_for_run("paused")
        self.assertEqual(waiting["valid"]["subtitles"], [1, 2, 3])
        self.assertNotIn("video_generation", waiting["outputs"])
        task_id = waiting["director_task"]["id"]
        def review(state, i, verdict="approved", status=200):
            return self.post("/review", dict(revision=state["revision"], target="generate_ref_images",
                                             scene_index=i, verdict=verdict, note="核对参考图"), status=status)
        review(waiting, 1, status=422)
        debug = self.plan("第 2 镜字幕改成“明早再见”", waiting["revision"])
        self.assertEqual(debug["return_to"], "剪辑清单")
        self.post("/run", debug["plan"])
        waiting = self.wait_for_run("paused")
        self.assertEqual(waiting["director_task"]["id"], task_id)
        self.assertEqual(waiting["outputs"]["subtitles"][1]["text"], "明早再见")
        key = fixtures.StudioIntegrationTests.upload_test_image(self)
        state = waiting
        for i in (1, 2, 3):
            state = self.post("/frames", dict(revision=state["revision"], scene_index=i, first=key))
            state = review(state, i, "rejected" if i == 2 else "approved")
        blocked = self.plan("继续未完成的工作。", state["revision"])
        self.assertIn("等待第 2 镜参考帧人工通过", str(blocked["goal"]["blockers"]))
        self.assertFalse(blocked["scopes"])
        self.post("/preview", dict(blocked["plan"], goal=dict(blocked["plan"]["goal"], require_frame_review=False)), status=409)
        state = review(state, 2)
        self.assertTrue(next(r["passed"] for r in state["director_task"]["checks"] if r["label"] == "参考帧人工审阅"))
        ready = self.plan("请继续上次任务", state["revision"])
        self.assertEqual(set(ready["scopes"]), {"video_generation", "quality_check", "timeline",
                                                "video_integration", "asset_management"})
        path = reference_path(self.root, self.project, key)
        original = path.read_bytes()
        path.write_bytes(original[:-1] + b"x")
        self.assertFalse(self.plan("继续", state["revision"])["scopes"])
        path.write_bytes(original)
        self.post("/run", ready["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], task_id)
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertTrue(done["outputs"]["video_integration"]["simulated"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_deferred_video_needs_a_fresh_confirm_after_approved_frames_no_submission(self):
        board = self.submit("先做分镜")
        key = fixtures.StudioIntegrationTests.upload_test_image(self)
        state = self.post("/frames", dict(revision=board["revision"], scene_index=1, first=key))
        plan = dict(revision=state["revision"], settings=state["settings"], nodes=["video_generation"],
                    goal=dict(require_frame_review=True), scene_indexes=[1], real_video=True)
        with patch("services.studio_generation.media_capabilities", return_value={"images":0, "videos":1}):
            first = self.post("/preview", plan)
            self.assertFalse(first["confirmation"])
            self.assertFalse(first["real_media"])
            self.assertFalse(first["scopes"])
            self.assertFalse(first["videos"])
            state = self.post("/run", plan)
            self.assertEqual(state["run"]["status"], "paused")
            state = self.post("/review", dict(revision=state["revision"], scene_index=1,
                                              target="generate_ref_images", verdict="approved"))
            ready = self.post("/resume-preview", dict(revision=state["revision"]))
            self.assertEqual(ready["errors"], [])
            self.assertTrue(ready["real_media"])
            self.assertTrue(ready["confirmation"])
            self.assertEqual(ready["videos"], 1)
            self.assertEqual(ready["scopes"], {"video_generation": [1]})
            self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_breakpoint_and_missing_media_are_both_preserved_on_resume(self):
        plan = self.plan("禁止视频生成，自动导出 MP4")["plan"]
        self.post("/run", dict(plan, pause_after="voiceover"))
        paused = self.wait_for_run("paused")
        pending = ["quality_check", "subtitles", "timeline", "video_integration", "asset_management"]
        self.assertEqual(paused["run"]["pending"], pending)
        goal = paused["director_task"]["id"]
        proposal = self.post("/resume-preview", dict(revision=paused["revision"]))
        self.assertEqual(proposal["scopes"], {"subtitles": [1, 2, 3]})
        self.assertEqual(proposal["plan"]["export_mode"], plan["export_mode"])
        self.assertFalse(proposal["errors"])
        self.post("/run", proposal["plan"])
        waiting = self.wait_for_run("paused")
        self.assertEqual(waiting["director_task"]["id"], goal)
        self.assertEqual(waiting["director_task"]["status"], "waiting_input")
        self.assertEqual(waiting["run"]["pending"], [k for k in pending if k != "subtitles"])
        self.assertNotIn("video_generation", waiting["outputs"])

    def test_user_can_narrow_waiting_delivery_to_available_shots(self):
        self.post("/run", self.plan("禁止生成视频，自动导出 MP4")["plan"])
        waiting = self.wait_for_run("paused")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/2?revision={waiting['revision']}",
                                        files={"file": ("original.mp4", b"LOCAL")})
        self.assertEqual(response.status_code, 200, response.text)
        s = response.json()
        cut = dict(scene_index=2, version_id=s["outputs"]["video_generation"][0]["version_id"],
                   clip_in=1, duration=3)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=[cut]))
        proposal = self.post("/resume-preview", dict(revision=s["revision"]))
        self.assertFalse(proposal["errors"])
        self.assertFalse(proposal["goal"]["blockers"])
        self.assertEqual(proposal["scopes"]["quality_check"], [2])
        self.assertEqual(proposal["videos"], 0)
        def local(clips, target, **kwargs):
            self.assertEqual(kwargs["cuts"], [(1, 3)])
            target.write_bytes(b"LOCAL-CUT")
            return dict(duration_seconds=3)
        with patch("tools.production.check_clip", fixtures.checked_fixture), patch(
                "services.project_media.render_local", side_effect=local):
            self.post("/run", dict(proposal["plan"], pause_after="video_integration"))
            checkpoint = self.wait_for_run("paused")
            archive = self.plan("继续", checkpoint["revision"])
            self.assertEqual(archive["scopes"], {"asset_management": [0]})
            self.assertEqual(archive["plan"]["export_mode"], "mock")
            self.post("/run", archive["plan"])
            s = self.wait_for_run()
        task = s["director_task"]
        self.assertEqual(task["id"], waiting["director_task"]["id"])
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["authorized"]["quality_check"], [1, 2, 3])
        self.assertEqual(next(row["scope"] for row in task["checks"] if row["label"] == "片段质检"), [2])
        s = self.post("/review", dict(revision=s["revision"], target="video_integration",
                                      scene_index=0, verdict="rejected", note="开头要延长一秒"))
        self.assertEqual(s["director_task"]["status"], "rejected")
        self.assertFalse(s["director_task"]["checks"][-1]["passed"])
        self.assertEqual(s["outputs"]["asset_management"]["acceptance"]["status"], "rejected")
        self.assertIn("goal", self.client.get(self.path + "/usage").json()["budgets"])
        s = self.post("/review", dict(revision=s["revision"], target="video_integration",
                                      scene_index=0, verdict="approved"))
        self.assertEqual(s["director_task"]["status"], "completed")
        self.assertTrue(s["director_task"]["checks"][-1]["passed"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

        # The file can disappear after approval. Reading the current project
        # should not write a new snapshot, discard the edit or repeat production.
        movie = media_path(self.root, self.project, s["outputs"]["video_integration"]["video_key"])
        for remove in (False, True):
            movie.unlink() if remove else movie.write_bytes(b"short")
            reopened = self.client.get(self.path).json()
            self.assertEqual(reopened["revision"], s["revision"])
            self.assertEqual(reopened["director_task"]["status"], "waiting_input")
            self.assertNotIn("acceptance", reopened["director_task"])
            self.assertEqual(reopened["status"]["video_integration"], "stale")
            rest = self.post("/resume-preview", dict(revision=s["revision"]))
            self.assertEqual(rest["scopes"], {"video_integration":[0], "asset_management":[0]})
            self.assertEqual(rest["plan"]["export_mode"], proposal["plan"]["export_mode"])
            self.assertFalse(rest["real_media"])
        with patch("services.project_media.render_local", side_effect=local):
            self.post("/run", rest["plan"])
            repaired = self.wait_for_run()
        self.assertEqual(repaired["director_task"]["id"], task["id"])
        self.assertEqual(repaired["outputs"]["asset_management"]["acceptance"]["status"], "unchecked")
        self.assertEqual(repaired["outputs"]["timeline"], s["outputs"]["timeline"])
        self.assertEqual([r["node"] for r in repaired["logs"][len(s["logs"]):]], ["video_integration", "asset_management"])

    def test_returned_film_uses_explicit_feedback_and_only_reopens_related_local_steps(self):
        initial = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2, 3):
                uploaded = self.client.post(f"{self.path}/footage/{i}?revision={initial['revision']}",
                                            files={"file": ("local.mp4", f"shot {i}".encode())})
                self.assertEqual(uploaded.status_code, 200, uploaded.text)
                initial = uploaded.json()
        plan = self.plan("禁止生成视频，自动导出 720p MP4", initial["revision"])["plan"]
        plan["goal_limits"] = dict(images=0, videos=0, text_requests=0)
        calls = []
        def render(clips, target, **options):
            calls.append(options)
            target.write_bytes(f"cut {len(calls)}".encode())
            return dict(duration_seconds=15)
        def reject(state, note):
            return self.post("/review", dict(revision=state["revision"], target="video_integration",
                                             scene_index=0, verdict="rejected", note=note))
        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.project_media.render_local", side_effect=render):
            self.post("/run", plan)
            original = self.wait_for_run()
            task_id = original["director_task"]["id"]
            rejected = reject(original, "开头再有节奏一点")
            preview = self.plan("继续", rejected["revision"])
            self.assertFalse(preview["scopes"])
            self.assertIn("尚未改变", str(preview["goal"]["blockers"]))
            self.post("/chat", dict(revision=rejected["revision"], message="按退回意见修改"), status=422)
            ignored = reject(rejected, "第 2 镜字幕改为“明早见”，重新生成视频")
            self.post("/chat", dict(revision=ignored["revision"], message="按退回意见修改"), status=422)
            ordered = reject(ignored, "按第3、2、1镜的顺序剪辑，每段取前2秒")
            draft = self.post("/chat", dict(revision=ordered["revision"], message="按退回意见修改"))["edit_proposal"]
            self.assertEqual([c["scene_index"] for c in draft["cuts"]], [3, 2, 1])
            rejected = reject(ordered, "第 2 镜字幕改为“明早见”")
            change = self.plan("按成片退回意见修改", rejected["revision"])
            self.assertEqual(self.store.get(self.project)["revision"], rejected["revision"])
            self.assertEqual(change["feedback_revision"], rejected["revision"])
            self.assertEqual(change["plan"]["changes"], [dict(scene_index=2, field="caption", value="明早见")])
            self.assertFalse(change["scopes"])
            self.assertEqual(change["return_to"], "本地 MP4")
            saved = self.post("/run", change["plan"])
            self.assertEqual(saved["director_task"]["id"], task_id)
            self.assertEqual(saved["outputs"]["video_generation"], original["outputs"]["video_generation"])
            resume = self.plan("继续", saved["revision"])
            self.assertEqual(resume["scopes"], dict(subtitles=[2], timeline=[0], video_integration=[0], asset_management=[0]))
            self.assertEqual(resume["plan"]["export_resolution"], "720p")
            self.assertEqual(resume["plan"]["goal_limits"]["videos"], 0)
            self.assertEqual(len(calls), 1)
            self.post("/run", resume["plan"])
            edited = self.wait_for_run()
        self.assertEqual(edited["director_task"]["id"], task_id)
        self.assertEqual(edited["director_task"]["status"], "completed")
        self.assertNotIn("rework", edited["director_task"])
        self.assertNotIn("acceptance", edited["director_task"])
        self.assertEqual(edited["outputs"]["asset_management"]["acceptance"]["status"], "unchecked")
        self.assertEqual(len(calls), 2)
        self.assertIn("明早见", [c["text"] for c in calls[-1]["subtitles"]])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_same_size_change_revokes_delivery_and_reuses_all_verified_inputs(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(f"{self.path}/footage/1?revision={s['revision']}",
                                        files={"file": ("local.mp4", b"original")})
            self.assertEqual(response.status_code, 200, response.text)
            s = response.json()
        clip = s["outputs"]["video_generation"][0]
        cut = dict(scene_index=1, version_id=clip["version_id"], clip_in=0, duration=3)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=[cut]))

        def render(files, target, **options):
            target.write_bytes(b"verified")
            return dict(duration_seconds=3)

        with patch("tools.production.check_clip", fixtures.checked_fixture), \
                patch("services.project_media.render_local", side_effect=render) as export:
            result = self.submit("禁止生成视频，自动导出 720p MP4", s)
            approved = self.post("/review", dict(revision=result["revision"], target="video_integration",
                                                  scene_index=0, verdict="approved"))
            movie = approved["outputs"]["video_integration"]
            key = movie["video_key"]
            self.assertEqual(self.client.get(f"{self.path}/media/{key}").content, b"verified")
            media_path(self.root, self.project, key).write_bytes(b"tampered")
            changed = self.client.get(self.path).json()
            self.assertEqual(changed["director_task"]["status"], "waiting_input")
            self.assertNotIn("acceptance", changed["director_task"])
            self.assertFalse(changed["valid"]["video_integration"])
            self.assertFalse(changed["valid"]["asset_management"])
            self.assertEqual(self.client.get(f"{self.path}/media/{key}").status_code, 409)
            self.assertEqual(export.call_count, 1)
            plan = self.plan("继续", changed["revision"])
            self.assertEqual(plan["scopes"], dict(video_integration=[0], asset_management=[0]))
            self.assertFalse(plan["real_media"])
            self.post("/run", plan["plan"])
            done = self.wait_for_run()
        self.assertEqual(export.call_count, 2)
        self.assertEqual(done["director_task"]["id"], result["director_task"]["id"])
        self.assertEqual(done["outputs"]["timeline"], result["outputs"]["timeline"])
        self.assertNotEqual(done["outputs"]["video_integration"]["video_key"], key)
        self.assertEqual(done["outputs"]["asset_management"]["acceptance"]["status"], "unchecked")

    def test_last_checkpoint_recovers_without_repeating_tool_or_delivery(self):
        complete = self.submit("先到剪辑清单")
        checkpoint = self.store.get(self.project, complete["logs"][-1]["revision"])
        self.assertEqual(checkpoint["run"]["status"], "running")
        self.assertFalse(checkpoint["run"]["pending"])
        checkpoint["revision"] = complete["revision"]
        self.store.save(checkpoint, "模拟在写入最终摘要前进程中断")
        restored = self.client.get(self.path).json()
        self.assertEqual(restored["run"]["status"], "success")
        self.assertEqual(restored["director_task"]["status"], "completed")
        self.assertEqual(restored["director_task"]["result_revision"], restored["revision"])
        self.assertEqual(restored["logs"], complete["logs"])
        self.assertEqual(restored["outputs"], complete["outputs"])
        self.post("/resume", dict(revision=restored["revision"]), status=422)

    def test_full_delivery_respects_shots_actually_used_by_edit(self):
        s = self.submit("先做分镜")
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], scene_indexes=[2],
                               nodes=self.nodes[5:8], reuse_valid=True))
        s = self.wait_for_run()
        clip, = s["outputs"]["video_generation"]
        cut = dict(scene_index=2, version_id=clip["version_id"], clip_in=0, duration=3)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=[cut, cut]))
        preview = self.post("/preview", dict(revision=s["revision"], settings=s["settings"],
                             nodes=self.nodes, goal={"deliverable": "manifest"}, reuse_valid=True))
        self.assertEqual(preview["errors"], [])
        self.assertEqual((preview["images"], preview["videos"]), (0, 0))
        self.assertEqual(preview["scopes"]["voiceover"], [2])
        self.assertEqual(preview["scopes"]["quality_check"], [2])
        self.post("/run", preview["plan"])
        s = self.wait_for_run()
        self.assertEqual(s["valid"]["video_generation"], [2])
        self.assertEqual(s["director_task"]["status"], "completed")
        self.assertEqual(s["outputs"]["video_integration"]["duration"], 6)

    def test_corrupt_original_blocks_delivery_but_finishes_sound(self):
        self.post("/run", dict(revision=0, nodes=self.nodes[:5], settings=dict(scene_count=1, duration_seconds=5)))
        s = self.wait_for_run()
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            result = self.client.post(f"{self.path}/footage/1?revision={s['revision']}",
                                      files={"file": ("original.mp4", b"broken")})
        preview = self.plan("自动导出 MP4", result.json()["revision"])
        with patch("services.project_media.render_local") as render:
            self.post("/run", preview["plan"])
            s = self.wait_for_run("paused")
            render.assert_not_called()
        self.assertEqual(s["director_task"]["status"], "waiting_input")
        self.assertIn("文件检查失败", s["run"]["detail"])
        self.assertEqual(s["valid"]["subtitles"], [1])
        self.assertNotIn("video_integration", s["outputs"])
        self.assertEqual(s["outputs"]["quality_check"][0]["file_status"], "failed")
        again = self.post("/resume-preview", {"revision": s["revision"]})
        self.assertIn("文件检查失败", str(again["goal"]["blockers"]))
        self.assertFalse(again["scopes"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_cached_bad_clip_defers_delivery_only_and_local_recheck_returns_to_goal(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2, 3):
                result = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}",
                                          files={"file": (f"take{i}.mp4", f"take{i}".encode())})
                self.assertEqual(result.status_code, 200, result.text)
                s = result.json()

        def offline_probe(root, project, row, ratio, *, cuts=()):
            report = fixtures.checked_fixture(root, project, row, ratio, cuts=cuts)
            if row["scene_index"] == 2:
                report.update(file_status="failed", warnings=["离线检查失败"])
            return report

        with patch("tools.production.check_clip", side_effect=offline_probe), \
                patch("services.project_media.render_local") as render:
            s = self.submit("只调试第 9 步", s)
            request = self.plan("禁止生成视频，自动导出 MP4", s["revision"])
            self.assertEqual(request["scopes"], {"voiceover": [1, 2, 3], "subtitles": [1, 2, 3]})
            self.assertEqual(request["goal"]["deferred"]["quality_check"], [2])
            self.assertIn("第 2 镜文件检查失败", str(request["goal"]["blockers"]))
            self.post("/run", request["plan"])
            blocked = self.wait_for_run("paused")
            self.assertEqual(blocked["valid"]["subtitles"], [1, 2, 3])
            inspect = self.plan("只复检文件异常的镜头", blocked["revision"])
            self.assertEqual(inspect["scopes"], {"quality_check": [2]})
            self.assertEqual(inspect["return_to"], "本地 MP4")
            self.post("/run", inspect["plan"])
            failed = self.wait_for_run("paused")
            self.assertEqual(failed["run"]["remaining"]["quality_check"], [2])
            self.assertIn("文件检查失败", failed["director_task"]["detail"])
            self.assertFalse(self.plan("继续", failed["revision"])["scopes"])
            render.assert_not_called()

        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", self.plan("重新检查文件异常的镜头", failed["revision"])["plan"])
            checked = self.wait_for_run("paused")
        self.assertEqual(checked["director_task"]["id"], blocked["director_task"]["id"])
        self.assertEqual(checked["run"]["pending"], ["timeline", "video_integration", "asset_management"])
        self.assertEqual(checked["outputs"]["voiceover"], blocked["outputs"]["voiceover"])
        self.assertEqual(checked["outputs"]["video_generation"], blocked["outputs"]["video_generation"])
        self.assertFalse(self.plan("继续", checked["revision"])["goal"]["blockers"])
        none = self.post("/chat", dict(revision=checked["revision"], message="只复检文件异常的镜头"))
        self.assertIn("没有", none["project"]["history"][-1]["content"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_changed_original_after_qc_returns_to_only_the_affected_shot(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=True, video_index=0)
        def upload(state, i, data):
            response = self.client.post(f"{self.path}/footage/{i}?revision={state['revision']}",
                                        files={"file": ("original.mp4", data)})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def render(files, target, **options):
            self.assertEqual([p.read_bytes() for p in files], [b"take1", b"fixed", b"take3"])
            target.write_bytes(b"local cut")
            return dict(duration_seconds=15)

        with patch("services.project_media.inspect_clip", return_value=info), \
             patch("services.studio_review.inspect_clip", return_value=info), \
             patch("services.studio_review._inspect_range"), \
             patch("services.project_media.render_local", side_effect=render) as renderer:
            for i in (1, 2, 3):
                s = upload(s, i, f"take{i}".encode())
            plan = self.plan("禁止生成视频，自动导出 MP4", s["revision"])["plan"]
            self.post("/run", dict(plan, pause_after="timeline", goal_limits={"images": 0, "videos": 0}))
            checked = self.wait_for_run("paused")
            plan = self.plan("继续", checked["revision"])
            self.assertEqual(list(plan["scopes"]), ["video_integration", "asset_management"])
            key = checked["outputs"]["video_generation"][1]["video_url"].removeprefix("studio-clip://")
            media_path(self.root, self.project, key).write_bytes(b"other")
            self.post("/run", plan["plan"])
            blocked = self.wait_for_run("paused")
            renderer.assert_not_called()
            self.assertEqual(blocked["director_task"]["status"], "waiting_input")
            self.assertEqual(blocked["run"]["remaining"]["quality_check"], [2])
            self.assertEqual(blocked["run"]["pending"], ["quality_check", "timeline", "video_integration", "asset_management"])
            self.assertEqual(blocked["outputs"]["quality_check"][1]["file_status"], "failed")
            self.assertFalse(blocked["valid"]["timeline"])
            self.assertEqual(blocked["director_task"]["findings"][-1]["scope"], [2])
            self.assertIn("第 2 镜", blocked["run"]["detail"])
            self.assertEqual(blocked["logs"][-1]["status"], "failed")
            fixed = upload(blocked, 2, b"fixed")
            resume = self.plan("继续未完成的执行", fixed["revision"])
            self.assertEqual(resume["scopes"], dict(quality_check=[2], timeline=[0], video_integration=[0], asset_management=[0]))
            self.post("/run", resume["plan"])
            done = self.wait_for_run()
            renderer.assert_called_once()
        self.assertEqual(done["director_task"]["id"], checked["director_task"]["id"])
        self.assertTrue(done["director_task"]["findings"][-1].get("resolved"))
        self.assertEqual(done["director_task"]["status"], "completed")
        for node in ("voiceover", "subtitles"):
            self.assertEqual(done["outputs"][node], checked["outputs"][node])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_full_workflow_breakpoint_accepts_a_scoped_chat_debug_run_without_losing_the_task(self):
        initial = self.plan("自动完成整片")["plan"]
        self.post("/run", dict(initial, pause_after="storyboard", goal_limits={"videos": 0, "images": 0}))
        paused = self.wait_for_run("paused")
        debug = self.plan("第 2 镜字幕改成“旅途愉快”", paused["revision"])
        self.assertEqual(debug["return_to"], "剪辑清单")
        self.assertEqual(debug["scopes"], {"voiceover": [2], "subtitles": [2]})
        self.post("/run", debug["plan"])
        after = self.wait_for_run("paused")
        self.assertEqual(after["run"]["id"], paused["run"]["id"])
        self.assertEqual(after["director_task"]["id"], paused["director_task"]["id"])
        self.assertEqual(after["run"]["remaining"]["subtitles"], [1, 3])
        resume = self.plan("继续未完成的执行", after["revision"])
        self.assertEqual(resume["plan"]["resume_id"], paused["run"]["id"])
        self.assertEqual(resume["plan"]["goal_limits"]["videos"], 0)
        for key in ("voiceover", "subtitles"):
            self.assertEqual(resume["scopes"][key], [1, 3])
        self.post("/run", resume["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["id"], paused["director_task"]["id"])
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual(done["outputs"]["subtitles"][1]["text"], "旅途愉快")
        self.assertEqual([r["scope"] for r in done["logs"] if r["node"] == "subtitles"], [[2], [1, 3]])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_storyboard_and_art_debug_return_to_checkpoint_and_only_reopen_changed_shots(self):
        planned = self.plan("执行全流程，在第 7 步后暂停")
        self.post("/run", dict(planned["plan"], goal_limits={"images": 0, "videos": 0}))
        paused = self.wait_for_run("paused")
        original = paused["director_task"]
        debug = self.plan("第 2 镜只调试第 5 步", paused["revision"])
        self.assertEqual(debug.get("return_to"), original["label"])
        self.assertNotIn("replaces_run", debug)
        self.assertEqual(debug["scopes"], {"storyboard": [2]})
        self.post("/run", debug["plan"])
        edited = self.wait_for_run("paused")
        self.assertEqual(edited["run"]["id"], paused["run"]["id"])
        for key in ("asset_binding", "generate_ref_images"):
            self.assertEqual(edited["run"]["remaining"][key], [2])
            self.assertEqual(edited["valid"][key], [1, 3])
        rest = self.plan("继续", edited["revision"])
        self.assertEqual(rest["scopes"]["generate_ref_images"], [2])
        self.assertNotIn("storyboard", rest["scopes"])
        art = self.plan("只调试第 6、7 步的第 2 镜", edited["revision"])
        self.assertEqual(art["scopes"], {"asset_binding": [2], "generate_ref_images": [2]})
        self.assertEqual(art.get("return_to"), original["label"])
        self.post("/run", art["plan"])
        ready = self.wait_for_run("paused")
        self.assertEqual(ready["director_task"]["id"], original["id"])
        self.assertEqual(ready["director_task"]["limits"], original["limits"])
        self.assertEqual(len(ready["director_task"]["local_runs"]), 2)
        rest = self.plan("继续未完成的执行", ready["revision"])
        self.assertEqual(rest["images"], 0)
        self.assertNotIn("asset_binding", rest["scopes"])
        self.assertEqual(rest["scopes"]["video_generation"], [1, 2, 3])
        self.post("/run", rest["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["director_task"]["status"], "completed")
        self.assertEqual([r["scope"] for r in done["logs"] if r["node"] == "generate_ref_images"],
                         [[1, 2, 3], [2]])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_partial_mock_frame_debug_finishes_manual_checkpoint_after_reload(self):
        board = self.submit("先做分镜")
        plan = dict(revision=board["revision"], settings=board["settings"], scene_indexes=[1, 3],
                    nodes=["asset_binding", "generate_ref_images"], pause_after="asset_binding")
        self.post("/run", plan)
        paused = self.wait_for_run("paused")
        debug = self.plan("第 1 镜只调试第 7 步", paused["revision"])
        self.assertEqual(debug.get("return_to"), "画布调试")
        self.post("/run", debug["plan"])
        updated = self.wait_for_run("paused")
        self.assertFalse(updated.get("director_task"))
        self.assertEqual(updated["run"]["id"], paused["run"]["id"])
        remaining = self.plan("继续", updated["revision"])
        self.assertEqual(remaining["scopes"], {"generate_ref_images": [3]})
        self.post("/run", remaining["plan"])
        self.assertEqual(self.wait_for_run()["valid"]["generate_ref_images"], [1, 3])

    def test_new_or_out_of_scope_task_warns_before_replacing_checkpoint(self):
        self.post("/run", self.plan("运行到第 11 步，在第 5 步后暂停")["plan"])
        paused = self.wait_for_run("paused")
        for text in ("只调试第 6 步", "执行全流程"):
            fresh = self.plan(text, paused["revision"])
            self.assertNotIn("return_to", fresh)
            self.assertEqual(fresh.get("replaces_run"), dict(label=paused["director_task"]["label"],
                                                           pending=["voiceover", "subtitles"]))
        self.assertNotIn("replaces_run", self.plan("继续", paused["revision"]))
        self.assertEqual(self.client.get(self.path).json()["revision"], paused["revision"])

    def test_manual_breakpoint_keeps_only_authorized_remaining_scenes_after_debugging(self):
        board = self.submit("先做分镜")
        base = dict(settings=board["settings"], revision=board["revision"], scene_indexes=[1, 3],
                    nodes=["voiceover", "subtitles"], pause_after="voiceover")
        self.post("/run", base)
        paused = self.wait_for_run("paused")
        self.assertFalse(paused.get("director_task"))
        debug = self.post("/preview", dict(base, revision=paused["revision"], nodes=["subtitles"],
                                           scene_indexes=[3], pause_after=""))
        self.assertEqual(debug["return_to"], "画布调试")
        self.post("/run", debug["plan"])
        after = self.wait_for_run("paused")
        self.assertFalse(after.get("director_task"))
        self.assertEqual(after["run"]["id"], paused["run"]["id"])
        rest = self.plan("请接着执行", after["revision"])
        self.assertEqual(rest["scopes"], {"subtitles": [1]})
        self.post("/run", rest["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["valid"]["subtitles"], [1, 3])
        self.assertFalse(done.get("director_task"))

    def test_manual_sound_debug_does_not_discard_waiting_mp4(self):
        self.post("/run", self.plan("禁止视频生成，自动导出 MP4")["plan"])
        s = self.wait_for_run("paused")
        original = s["director_task"]
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], scene_indexes=[2],
                               nodes=["voiceover", "subtitles"]))
        after = self.wait_for_run("paused")
        self.assertEqual(after["director_task"]["id"], original["id"])
        self.assertEqual(after["run"]["id"], s["run"]["id"])
        self.assertEqual(after["logs"][-1]["node"], "subtitles")
        self.assertEqual(after["logs"][-1]["scope"], [2])
        self.assertEqual(after["outputs"]["voiceover"][0], s["outputs"]["voiceover"][0])
        self.assertNotEqual(after["outputs"]["voiceover"][1], s["outputs"]["voiceover"][1])
        self.assertNotIn("voiceover", after["run"]["pending"])
        rest = self.post("/resume-preview", dict(revision=after["revision"]))
        self.assertEqual(rest["goal"]["deliverable"], "mp4")
        self.assertEqual(rest["errors"], [])
        self.assertTrue(rest["goal"]["blockers"])
        self.assertFalse(rest["real_media"])

    def test_chat_debug_returns_to_delivery_with_scope_budget_and_review_intact(self):
        plan = self.plan("禁止生成视频，自动导出 MP4，先人工审片")["plan"]
        self.post("/run", dict(plan, goal_limits={"images": 0, "videos": 0}))
        waiting = self.wait_for_run("paused")
        original = waiting["director_task"]
        preview = self.plan("把第2镜字幕改为“天色已晚”", waiting["revision"])
        self.assertEqual(preview["return_to"], original["label"])
        self.assertEqual(preview["scopes"], {"subtitles": [2]})
        self.post("/run", preview["plan"])
        after = self.wait_for_run("paused")
        task = after["director_task"]
        self.assertEqual(after["outputs"]["subtitles"][1]["text"], "天色已晚")
        self.assertEqual(after["outputs"]["voiceover"], waiting["outputs"]["voiceover"])
        self.assertEqual(after["run"]["id"], waiting["run"]["id"])
        for key in ("id", "limits", "forbidden", "require_review", "authorized", "attempts", "replans"):
            self.assertEqual(task[key], original[key], key)
        debug, = task["local_runs"]
        self.assertEqual(debug["status"], "success")
        trace, = debug["traces"]
        logs = self.client.get(self.path + "/trace/" + str(trace["revision"])).json()
        self.assertEqual(logs["entry"]["scope"], [2])
        only = self.plan("第1镜旁白改为“开场”，先不配音", after["revision"])
        self.assertFalse(only["scopes"])
        saved = self.post("/run", only["plan"])
        self.assertEqual(saved["director_task"]["id"], task["id"])
        rest = self.plan("继续", saved["revision"])
        self.assertEqual(rest["scopes"], {"voiceover": [1], "subtitles": [1]})
        self.assertTrue(rest["plan"]["goal"]["require_review"])
        self.assertEqual(rest["plan"]["goal_limits"]["videos"], 0)
        self.assertFalse(rest["real_media"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_canvas_pending_receipts_only_include_interrupted_shots_until_reconciliation(self):
        state = self.store.get(self.project)
        job = uuid4().hex
        state = self.store.save(state, "调度", dispatch=dict(job=job, charges=[
            Charge("generate_ref_images", i, "image", 1, {}) for i in (1, 2)]))
        rt = self.store.runtime
        Operation(rt, job, "generate_ref_images", 2).before_send("image", 1)
        def pending():
            return self.client.get(self.path).json()["review"]["pending_receipts"]
        self.assertEqual(pending(), [])
        with rt.db(write=True) as db:
            db.execute("UPDATE studio_leases SET expires=0 WHERE job=?", (job,))
        self.assertEqual(pending(), [2])
        operations = self.client.get(self.path + "/usage").json()["operations"]
        pending_op = next(r for r in operations if r["status"] == "unknown")
        self.assertEqual(pending_op["scene"], 2)
        self.post("/operations/" + pending_op["id"] + "/reconcile",
                  dict(action="released", revision=state["revision"], note="模拟回执确认未收到"))
        self.assertEqual(pending(), [])

    def test_recovered_shots_use_original_inputs_and_keep_the_roles_of_tail_frames(self):
        from harness.recovery import _image_candidate, _same_shot
        from services.shot_design import media_input_context
        from services.studio_assets import reference_path
        self.submit("先做分镜")
        state = self.store.get(self.project)
        step = "generate_ref_images"
        self.post("/run", dict(revision=state["revision"], nodes=["asset_binding"], settings=state["settings"]))
        self.wait_for_run()
        first = fixtures.StudioIntegrationTests.upload_test_image(self)
        tail = fixtures.StudioIntegrationTests.upload_test_image(self, variant=2)
        state = self.store.get(self.project)
        state.pop("director_task", None)
        job = uuid4().hex
        state["settings"]["frame_mode"] = "first_last_frame"
        state["run"] = dict(id=job, status="running", active=[step], pending=[step], remaining={step: [1]},
                            plan=dict(settings=state["settings"], nodes=[step], scene_indexes=[1], real_images=True),
                            dispatched_inputs={step: {"1": media_input_context(state, step, 1)}})
        spec = {"mode": "first_last_frame", "reuse_first_url": "studio-reference://" + first}
        s = self.store.save(state, "原任务", dispatch=dict(job=job, charges=[Charge(step, 1, "image", 1, spec)]))
        rt = self.store.runtime
        receipt = Operation(rt, job, step, 1)
        receipt.before_send("image", 1)
        receipt.saved("studio-reference://" + tail)
        with rt.db(write=True) as db:
            rt.release(db, job)
        row, = rt.report(self.project)["operations"]
        op = rt.find(self.project, row["id"])
        shots = s["outputs"]["storyboard"]
        shots[1]["description"] = "另一镜变更为街灯远景"
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        self.assertTrue(_same_shot(s, op))
        self.assertFalse(_same_shot(dict(s, locks={"video_generation": [1]}), op))
        self.assertFalse(_same_shot(dict(s, memory=["全片增加红色围巾"]), op))
        shots[0]["first_frame_intent"] = "更换第一镜的构图"
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))
        self.assertFalse(_same_shot(s, op))
        recovered = self.post("/operations/" + row["id"] + "/reconcile", dict(action="recover", revision=s["revision"]))
        self.assertFalse(recovered["valid"].get(step))
        self.assertEqual(recovered["recovered_frames"][0]["keys"], [first, tail])
        self.assertEqual(rt.report(self.project)["budgets"]["project"]["used"]["images"], 1)
        reference_path(self.root, self.project, first).unlink()
        tail_only = _image_candidate(s, self.root, op)
        self.assertTrue(tail_only["tail_only"])
        self.assertEqual(tail_only["keys"], [tail])

    def test_director_mixes_saved_cuts_without_rewriting_picture_or_unmentioned_tracks(self):
        current = self.submit("先到剪辑清单")
        clips = current["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=clips[i-1]["version_id"], clip_in=n/10,
                     duration=2, muted=i == 3, transition="fade") for n, i in enumerate([2, 3, 2, 1])]
        s = self.post("/edit-decision", dict(revision=current["revision"], cuts=cuts,
                                             mix=dict(source=40, narration=90, music=0, duck=True)))
        before = self.store.get(self.project)

        def chat(text, status=200):
            return self.post("/chat", dict(revision=s["revision"], message=text), status=status)

        msg = "原声音量调到25%，旁白调至105%，第2镜原声静音，恢复第3镜原声，先看剪辑清单"
        draft = chat(msg)["edit_proposal"]
        self.assertTrue(draft["manifest"])
        self.assertEqual(draft["delivery"]["deliverable"], "manifest")
        self.assertEqual(draft["mix"], dict(source=25, narration=105, music=0, duck=True))
        self.assertEqual(draft["cuts"], [dict(c, muted=c["scene_index"] == 2) for c in cuts])
        self.assertEqual(draft["mix_changes"]["muted"], [1, 3])
        self.assertEqual(draft["mix_changes"]["unmuted"], [2])
        self.assertEqual(draft["mix_changes"]["before"], s["edit_decision"]["mix"])
        restore = chat("把第3镜原声恢复")["edit_proposal"]
        self.assertEqual(restore["mix"], s["edit_decision"]["mix"])
        self.assertEqual(restore["cuts"], [dict(c, muted=False) for c in cuts])
        for bad in ("原声音量调到201%", "原声调到30%，原声音量40%", "旁白音量调到-10%",
                    "原声音量降低20%", "配乐音量10%", "第4镜原声静音", "原声0%，旁白0%",
                    "第2镜原声调到25%", "原声20%，顺便替换画面", "第2镜原声静音，恢复第2镜原声",
                    "旁白0%，先试听定版，再导出 MP4"):
            with self.subTest(bad=bad):
                chat(bad, status=422)
        self.assertEqual(self.store.get(self.project), before)
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "instruction", "cuts", "mix")})
        ready = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertEqual(set(ready["scopes"]), {"timeline", "video_integration"})
        self.assertEqual(ready["reused"]["quality_check"], [1, 2, 3])
        self.post("/run", ready["plan"])
        done = self.wait_for_run()
        self.assertEqual(done["outputs"]["video_integration"]["mix"], draft["mix"])
        self.assertEqual([r["muted"] for r in done["outputs"]["timeline"]], [True, False, True, False])
        for step in ("storyboard", "video_generation", "quality_check", "voiceover", "subtitles"):
            self.assertEqual(done["outputs"][step], before["outputs"][step])
        self.assertFalse(self.store.runtime.report(self.project)["operations"])

    def test_mix_draft_never_drops_missing_shots_and_can_follow_up_with_local_export(self):
        s = self.submit("先做分镜")
        self.post("/run", dict(revision=s["revision"], settings=s["settings"], nodes=list(DEPS)[5:8],
                               scene_indexes=[2]))
        partial = self.wait_for_run()
        for message in ("把第2镜移到开头", "原声调至50%"):
            self.post("/chat", dict(revision=partial["revision"], message=message), status=422)
        s = self.submit("先到剪辑清单", partial)
        with patch("services.project_media.inspect_music", return_value=3):
            response = self.client.post(f"{self.path}/music?revision={s['revision']}&mixing=true",
                                        files={"file": ("mix.wav", b"music")})
        self.assertEqual(response.status_code, 200, response.text)
        s = response.json()
        text = "混音：原声20%，配乐30%，旁白时自动压低配乐，先人工审片，再导出720p MP4"
        draft = self.post("/chat", dict(revision=s["revision"], message=text))["edit_proposal"]
        self.assertEqual(draft["mix"], dict(narration=100, music=30, source=20, duck=True))
        self.assertEqual(draft["delivery"]["resolution"], "720p")
        self.assertTrue(draft["delivery"]["require_review"])
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "instruction", "cuts", "mix")})
        preview = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertTrue(preview["goal"]["blockers"])
        self.assertFalse(preview["real_media"])
        self.assertEqual(preview["plan"]["export_mode"], "narration")
        self.assertNotIn("video_generation", preview["plan"]["nodes"])

    def test_saved_mix_updates_paused_delivery_without_dropping_scope_or_review(self):
        s = self.submit("先到剪辑清单")
        job = self.plan("禁止生成视频，先人工审片，再自动导出720p MP4", s["revision"])["plan"]
        self.assertEqual(job["export_mode"], "source")
        job["goal_limits"] = dict(images=0, videos=0, text_requests=0)
        self.post("/run", job)
        waiting = self.wait_for_run("paused")
        task_id = waiting["director_task"]["id"]
        text = "原声调到23%，旁白105%，第2镜原声静音，再导出MP4"
        draft = self.post("/chat", dict(revision=waiting["revision"], message=text))["edit_proposal"]
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "instruction", "cuts", "mix")})
        delivery = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        resumed = self.plan("继续", saved["revision"])
        for preview in (delivery, resumed):
            self.assertEqual(preview["errors"], [])
            self.assertEqual(preview["plan"]["resume_id"], waiting["run"]["id"])
            self.assertEqual(preview["plan"]["export_mode"], "narration")
            self.assertEqual(preview["plan"]["export_resolution"], "720p")
            self.assertTrue(preview["goal"]["require_review"])
            self.assertEqual(preview["plan"]["goal_limits"]["videos"], 0)
            self.assertFalse(preview["real_media"])
        self.post("/preview", dict(resumed["plan"], export_mode="source"), status=409)
        self.post("/run", resumed["plan"])
        updated = self.wait_for_run("paused")
        self.assertEqual(updated["director_task"]["id"], task_id)
        self.assertEqual(updated["director_task"]["export_mode"], "narration")
        self.assertEqual(updated["outputs"]["voiceover"], s["outputs"]["voiceover"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_saved_mix_cannot_remove_required_audition_on_resume(self):
        s = self.submit("先到剪辑清单")
        job = self.plan("禁止生成视频，旁白先试听定版，再自动导出 MP4", s["revision"])["plan"]
        self.assertTrue(job["goal"]["require_voice_review"])
        with patch("services.project_media.synthesize_narration", side_effect=fixtures.speech_fixture):
            self.post("/run", job)
            waiting = self.wait_for_run("paused")
        draft = self.post("/chat", dict(revision=waiting["revision"], message="原声80%，旁白0%"))["edit_proposal"]
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "instruction", "cuts", "mix")})
        resumed = self.post("/chat", dict(revision=saved["revision"], message="继续"))
        self.assertTrue(resumed["goal"]["require_voice_review"])
        self.assertEqual(resumed["plan"]["export_mode"], "narration")
        self.assertIn("旁白", str(resumed["errors"]))
        self.post("/run", resumed["plan"], status=422)
        self.assertEqual(self.store.get(self.project)["revision"], saved["revision"])

    def test_broken_music_blocks_only_delivery_and_reupload_repairs_the_original_key(self):
        from services.project_media import music_path

        s = self.submit("先做分镜")
        with patch("services.project_media.inspect_clip", return_value=SimpleNamespace(
                width=720, height=1280, duration=6, has_audio=True)):
            imported = self.client.post(f"{self.path}/footage/2?revision={s['revision']}",
                                        files={"file": ("existing.mp4", b"original")})
            self.assertEqual(imported.status_code, 200, imported.text)
            s = imported.json()

        def upload(state):
            with patch("services.project_media.inspect_music", return_value=3):
                result = self.client.post(f"{self.path}/music?revision={state['revision']}&mixing=true",
                                          files={"file": ("mix.wav", b"soundtrack")})
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()

        s = upload(s)
        cut = dict(scene_index=2, version_id=s["outputs"]["video_generation"][0]["version_id"],
                   duration=3, clip_in=1)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=[cut],
                                             mix=dict(source=60, narration=0, music=30)))
        key = s["settings"]["music_key"]
        track = music_path(self.root, self.project, key)
        track.write_bytes(b"wrong song")
        preview = self.post("/delivery-preview", dict(revision=s["revision"], delivery=dict(deliverable="mp4")))
        self.assertIn("背景音乐", str(preview["goal"]["blockers"]))
        self.assertEqual(set(preview["scopes"]), {"quality_check", "voiceover", "subtitles"})
        self.assertIn("背景音乐", self.client.get(self.path).json()["review"]["music_issue"])
        self.assertNotEqual(self.client.get(self.path + "/music/" + key).status_code, 200)
        direct = self.post("/preview", dict(preview["plan"], goal=None))
        self.assertIn("背景音乐", str(direct["errors"]))
        with patch("tools.production.check_clip", fixtures.checked_fixture), patch(
                "services.project_media.render_local", side_effect=AssertionError("must defer rendering")):
            self.post("/run", preview["plan"])
            waiting = self.wait_for_run("paused")
        task_id = waiting["director_task"]["id"]
        self.assertEqual(waiting["director_task"]["status"], "waiting_input")
        self.assertEqual(waiting["valid"]["subtitles"], [2])
        repaired = upload(waiting)
        self.assertEqual(repaired["settings"]["music_key"], key)
        self.assertEqual(track.read_bytes(), b"soundtrack")
        self.assertFalse(repaired["review"]["music_issue"])
        self.assertEqual(repaired["director_task"]["id"], task_id)
        self.assertEqual(repaired["edit_decision"], s["edit_decision"])
        resumed = self.plan("继续", repaired["revision"])
        self.assertEqual(resumed["errors"], [])
        self.assertFalse(resumed["goal"]["blockers"])
        self.assertEqual(set(resumed["scopes"]), {"timeline", "video_integration", "asset_management"})
        track.unlink()
        self.assertIn("背景音乐", str(self.plan("继续", repaired["revision"])["goal"]["blockers"]))
        self.assertFalse(self.store.runtime.report(self.project)["operations"])

    def test_retrieve_receipt_after_crash_never_recreates_a_job(self):
        s = self.store.get(self.project)
        job = uuid4().hex
        spec = dict(model="fixture", duration=5, ratio="9:16", resolution="480p",
                    items=[], action="测试", card_ids=[], prompt="", references=[], estimate={})
        s["artwork"] = dict(id=job, name="素材短片", status="running", kind="clip")
        s = self.store.save(s, "素材任务", dispatch=dict(job=job, charges=[Charge("asset_video", 0, "video", 1, spec, 90)]))
        op = Operation(self.store.runtime, job, "asset_video", 0)
        op.before_send("video",1)
        op.received("existing-receipt")
        with self.store.runtime.db(write=True) as db:
            db.execute("UPDATE studio_leases SET expires=0")
        usage = self.client.get(self.path + "/usage").json()
        row, = usage["operations"]
        self.assertEqual((row["status"], row["external_id"]), ("submitted","existing-receipt"))
        key = self.file().name
        route = "/operations/" + row["id"] + "/reconcile"
        with patch("services.media.MediaService._ark_create_task") as create, patch(
                "services.media.MediaService.recover_studio_clip", return_value=dict(video_url="studio-clip://" + key,
                 task_id="existing-receipt", usage_fen=75)) as fetch:
            recovered = self.post(route, dict(action="recover", revision=s["revision"]))
            self.post(route, dict(action="recover", revision=recovered["revision"]), status=409)
            fetch.assert_called_once_with("existing-receipt", spec)
            create.assert_not_called()
        self.assertEqual(recovered["asset_clips"][0]["video_url"],"studio-clip://" + key)
        report = self.client.get(self.path + "/usage").json()
        self.assertEqual(report["budgets"]["project"]["used"]["video_fen"], 75)
        self.assertEqual(report["operations"][0]["sent"], 1)

    def test_recovery_excludes_other_writers_and_reuses_a_verified_download_after_interruption(self):
        job = uuid4().hex
        spec = dict(model="fixture", duration=5, ratio="9:16", resolution="480p", items=[], action="茶山",
                    card_ids=[], prompt="", references=[], estimate={})
        rt = self.store.runtime
        saved = self.store.save(self.store.get(self.project), "回执", dispatch=dict(
            job=job, charges=[Charge("asset_video", 0, "video", 1, spec, 90)]))
        op = Operation(rt, job, "asset_video", 0)
        op.before_send("video", 1)
        op.received("interrupted-download")
        with rt.db(write=True) as db:
            rt.release(db, job)
        row, = rt.report(self.project)["operations"]
        path = "/operations/" + row["id"] + "/reconcile"
        request = dict(action="recover", revision=saved["revision"])
        source = self.file(data=b"take")
        querying, unblock = Event(), Event()

        def download(identifier, order):
            querying.set()
            self.assertTrue(unblock.wait(8))
            return dict(video_url="studio-clip://" + source.name, task_id=identifier, usage_fen=71,
                        completion_tokens=1500, actual_size="720×1280", sha256=hashlib.sha256(b"take").hexdigest())

        with ThreadPoolExecutor(max_workers=1) as pool, patch(
                "services.media.MediaService.recover_studio_clip", side_effect=download) as fetch:
            # Simulate a worker losing its last project write after it has the downloaded file.
            with patch.object(self.store, "save", side_effect=Conflict("模拟项目写入中断")):
                first = pool.submit(self.post, path, request, 409)
                try:
                    self.assertTrue(querying.wait(5))
                    peer = StudioStore(self.store.path)
                    self.assertTrue(peer.runtime.active(self.project))
                    with self.assertRaises(Conflict):
                        peer.save(saved, "并发人工修改")
                    self.post(path, request, status=409)
                    self.post(path, dict(request, action="released", note="冲突"), status=409)
                finally:
                    unblock.set()
                self.assertIn("中断", first.result()["detail"])
            self.assertFalse(rt.active(self.project))
            stored = rt.find(self.project, row["id"])
            self.assertEqual((stored["status"], stored["actual"]), ("stored", 71))
            source.write_bytes(b"edit")
            self.assertIn("校验值", self.post(path, request, status=422)["detail"])
            source.write_bytes(b"take")
            s = self.post(path, request)
            fetch.assert_called_once_with("interrupted-download", spec)
        self.assertEqual(s["asset_clips"][0]["completion_tokens"], 1500)
        self.assertEqual(s["asset_clips"][0]["actual_size"], "720×1280")
        done, = rt.report(self.project)["operations"]
        self.assertEqual((done["status"], done["sent"], done["actual"]), ("done", 1, 71))
        self.assertFalse(rt.active(self.project))

    def test_adopt_clip_only_target_and_undo(self):
        old = self.submit("自动完成整片")
        key = self.file().name
        state = self.store.get(self.project)
        state["asset_clips"] = [dict(action="试拍", duration=6, ratio="9:16", items=[], video_url="studio-clip://" + key)]
        state = self.store.save(state, "放入已有独立候选")
        info = SimpleNamespace(width=720,height=1280,duration=6,has_audio=False)
        with patch("services.studio_choices.inspect_clip", return_value=info):
            proposal = self.post("/chat",dict(message="把刚才试拍的片段从第1秒放到第2镜，先看剪辑清单",revision=state["revision"]))
            self.assertTrue(proposal["manifest"])
            view = proposal["adoption"]
            self.assertEqual((view["scene_index"],view["offset"],view["end"],view["videos"]), (2,1,6,0))
            action = {k:view[k] for k in ("revision","clip_id","scene_index","offset")}
            self.post("/asset-clips/adopt/preview", {**action, "offset":2}, status=422)
            self.post("/asset-clips/adopt", action, status=409)
            response = self.client.post(self.path + "/asset-clips/adopt",json=action,
                                        headers={"x-studio-confirm":view["receipt"]})
        self.assertEqual(response.status_code,200,response.text)
        fresh = response.json()
        self.assertEqual(fresh["outputs"]["video_generation"][1]["clip_in"],1)
        self.assertEqual(fresh["valid"]["quality_check"],[1,3])
        self.assertEqual(fresh["status"]["timeline"],"stale")
        for key in ("generate_ref_images","voiceover","subtitles"):
            self.assertEqual(old["outputs"][key],fresh["outputs"][key])
        locked = self.post("/lock",dict(revision=fresh["revision"],locked=True,node="video_generation",scene_index=2))
        self.post("/asset-clips/adopt/preview", {**action,"revision":locked["revision"]},status=422)
        unlocked = self.post("/lock",dict(revision=locked["revision"],locked=False,node="video_generation",scene_index=2))
        original = old["outputs"]["video_generation"]
        undone = self.post("/video-version",dict(revision=unlocked["revision"],scene_index=2,version_id=original[1]["version_id"]))
        self.assertEqual(undone["outputs"]["video_generation"],original)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_single_adoption_can_relink_repeated_cuts_and_debug_manifest_inside_mp4(self):
        s = self.submit("先到剪辑清单")
        versions = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=versions[i-1]["version_id"], clip_in=start, duration=2,
                     transition="fade", muted=True) for i, start in [(2, 0), (1, 0), (2, 3)]]
        mix = dict(source=60, narration=0, music=0)
        edited = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts, mix=mix))
        plan = self.plan("禁止生成视频，自动导出 720p MP4，先人工审片", edited["revision"])["plan"]
        self.post("/run", dict(plan, goal_limits={"videos": 0}))
        waiting = self.wait_for_run("paused")
        state = self.store.get(self.project)
        clip = dict(clip_id=uuid4().hex, duration=6, ratio="9:16", items=[], action="茶室推镜",
                    video_url="studio-clip://" + self.file().name)
        state["asset_clips"] = [clip]
        state = self.store.save(state, "加入独立候选")
        action = dict(revision=state["revision"], clip_id=clip["clip_id"], scene_index=2, offset=1)
        target = self.path + "/asset-clips/adopt?sync_edit=true"
        info = SimpleNamespace(width=720, height=1280, duration=6, has_audio=False)
        with patch("services.studio_choices.inspect_clip", return_value=info):
            view = self.post("/asset-clips/adopt/preview", action)
            self.assertEqual([(c["position"], c["clip_in"], c["end"]) for c in view["edit_changes"]],
                             [(1, 1, 3), (3, 4, 6)])
            wrong = self.client.post(target, json=action, headers={"X-Studio-Confirm": view["receipt"]})
            self.assertEqual(wrong.status_code, 409)
            self.assertEqual(self.store.get(self.project)["revision"], state["revision"])
            saved = self.client.post(target, json=action, headers={"X-Studio-Confirm": view["sync_receipt"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        adopted = saved.json()
        new = adopted["outputs"]["video_generation"][1]
        decision = adopted["edit_decision"]
        self.assertEqual(decision["mix"]["source"], 60)
        self.assertEqual(decision["cuts"][1], edited["edit_decision"]["cuts"][1])
        for n, offset in [(0, 1), (2, 4)]:
            self.assertEqual(decision["cuts"][n], {**cuts[n], "version_id":new["version_id"], "clip_in":offset})
        preview = self.plan("先看剪辑清单", adopted["revision"])
        self.assertEqual(preview["return_to"], "本地 MP4")
        self.assertEqual(preview["scopes"], {"quality_check": [2], "timeline": [0], "video_integration": [0]})
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", preview["plan"])
            after = self.wait_for_run("paused")
        self.assertEqual(after["director_task"]["id"], waiting["director_task"]["id"])
        self.assertTrue(after["outputs"]["video_integration"]["simulated"])
        self.assertIn("video_integration", after["run"]["pending"])
        self.assertEqual([t["clip_in"] for t in after["outputs"]["timeline"]], [1, 0, 4])
        resume = self.plan("继续", after["revision"])
        self.assertEqual(resume["plan"]["goal_limits"]["videos"], 0)
        self.assertEqual(resume["plan"]["export_resolution"], "720p")
        self.assertIn("等待导入或采用第 1 镜原片", resume["goal"]["blockers"])
        self.assertIn("等待人工审片通过第 2 镜", resume["goal"]["blockers"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_relink_draft_follows_original_in_points_after_upload_and_history_switch(self):
        s = self.submit("先到剪辑清单")
        clips = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=clips[i-1]["version_id"], clip_in=start, duration=1.5,
                     transition="fade", muted=True) for i, start in [(2, .25), (1, 0), (2, 3)]]
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts,
                                             mix=dict(source=70, narration=0, music=0)))
        self.post("/run", self.plan("禁止生成视频，自动导出720p MP4，先人工审片", s["revision"])["plan"])
        waiting = self.wait_for_run("paused")
        info = SimpleNamespace(width=720, height=1280, duration=8, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            result = self.client.post(self.path + f"/footage/2?revision={waiting['revision']}&offset=1.75",
                                      files={"file": ("take.mp4", b"local")})
        self.assertEqual(result.status_code, 200, result.text)
        s = result.json()
        self.assertEqual(s["review"]["stale_references"], [2])
        self.assertEqual(s["edit_decision"], waiting["edit_decision"])
        message = "同步剪辑引用，先人工审片，再导出720p MP4"
        draft = self.post("/chat", dict(revision=s["revision"], message=message))["edit_proposal"]
        manual = self.post("/edit-decision/relink", dict(revision=s["revision"]))
        self.assertEqual(manual["cuts"], draft["cuts"])
        self.assertEqual(draft["mix"], waiting["edit_decision"]["mix"])
        self.assertEqual([r["position"] for r in draft["relinks"]], [1, 3])
        self.assertEqual([r["clip_in"] for r in draft["cuts"]], [2, 0, 4.75])
        self.assertEqual(draft["cuts"][1], cuts[1])
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
        payload = {k: draft[k] for k in ("revision", "cuts", "mix", "instruction")}

        def confirm(body, receipt=draft["relink_receipt"]):
            return self.client.post(self.path + "/edit-decision", json=body, headers={"X-Studio-Confirm":receipt})

        self.assertEqual(confirm(payload, "wrong").status_code, 409)
        self.assertEqual(confirm(dict(payload, cuts=draft["cuts"][:-1])).status_code, 409)
        source = media_path(self.root, self.project, s["outputs"]["video_generation"][1]["video_url"].split("//")[1])
        source.write_bytes(b"other")
        self.assertEqual(confirm(payload).status_code, 422)
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
        source.write_bytes(b"local")
        saved = confirm(payload).json()
        self.assertEqual(saved["edit_decision"]["cuts"], draft["cuts"])
        self.assertEqual(saved["review"]["stale_references"], [])
        self.assertEqual(saved["director_task"]["id"], waiting["director_task"]["id"])
        rest = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertEqual(rest["plan"]["resume_id"], waiting["run"]["id"])
        self.assertEqual(rest["scopes"], {"quality_check": [2]})
        self.assertFalse(rest["errors"])
        self.assertIn("等待人工审片通过第 2 镜", rest["goal"]["blockers"])
        restored = self.post("/video-version", dict(revision=saved["revision"], scene_index=2,
                                                   version_id=clips[1]["version_id"]))
        undo = self.post("/chat", dict(revision=restored["revision"], message="修复时间线引用，先看剪辑清单"))
        self.assertEqual(undo["edit_proposal"]["cuts"], cuts)
        self.assertTrue(undo["edit_proposal"]["simulated"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_relink_cannot_guess_unavailable_versions_or_trim_an_overrun(self):
        s = self.submit("先到剪辑清单")
        old = s["outputs"]["video_generation"][0]
        info = SimpleNamespace(width=720, height=1280, duration=8, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            s = self.client.post(self.path + f"/footage/1?revision={s['revision']}&offset=2",
                                 files={"file": ("long.mp4", b"long")}).json()
        row = s["outputs"]["video_generation"][0]
        cuts = [dict(scene_index=1, version_id=row["version_id"], clip_in=t, duration=1) for t in (2.5, 7)]
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts))
        self.post("/edit-decision/relink", dict(revision=s["revision"]), status=422)
        s = self.post("/video-version", dict(revision=s["revision"], scene_index=1, version_id=old["version_id"]))
        blocked = self.post("/edit-decision/relink", dict(revision=s["revision"]), status=422)
        self.assertIn("第 2 段", blocked["detail"])
        self.assertEqual(self.store.get(self.project)["edit_decision"], s["edit_decision"])
        current = self.store.get(self.project)
        current["video_versions"] = []
        s = self.store.save(current, "旧版本记录缺失")
        missing = self.post("/edit-decision/relink", dict(revision=s["revision"]), status=422)
        self.assertIn("旧版", missing["detail"])

    def test_relink_refuses_out_of_bounds_or_unrelated_cut_versions(self):
        from services.studio_edit import replacement_cuts
        cut = dict(version_id="v1", scene_index=1, clip_in=.5, duration=2)
        state = dict(edit_decision=dict(cuts=[cut]))
        previous = dict(version_id="v1", clip_in=1)
        candidate = dict(scene_index=1, clip_in=0, source_duration=6)
        issue = replacement_cuts(state, previous, candidate)
        self.assertIn("超出", issue["edit_issue"])
        self.assertNotIn("edit_changes", issue)
        candidate["clip_in"] = 1.5
        self.assertEqual(replacement_cuts(state, previous, candidate)["edit_changes"][0]["clip_in"], 1)
        cut.update(version_id="v2")
        self.assertIn("其他版本", replacement_cuts(state, previous, candidate)["edit_issue"])

    def test_trial_keeps_historical_memory_and_cannot_apply_stale_inputs(self):
        s = self.submit("先做分镜")
        version = next(row["revision"] for row in s["logs"] if row["node"] == "outline_gen")
        endpoint = f"/trace/{version}/trial"
        experiment = self.post(endpoint,dict(revision=s["revision"]))
        self.assertEqual(s["revision"],self.client.get(self.path).json()["revision"])
        self.assertFalse(experiment["blockers"])
        self.assertIn("studio_mock",experiment["provenance"]["templates"])
        s = self.post("/trials/" + experiment["id"] + "/adopt",dict(revision=s["revision"]))
        self.assertEqual(s["status"]["storyboard"],"stale")
        updated = self.post("/chat",dict(message="记住：全片采用蓝色调",revision=s["revision"]))["project"]
        stale = self.post(endpoint,dict(revision=updated["revision"]))
        self.assertTrue(stale["blockers"])
        self.post("/trials/" + stale["id"] + "/adopt",dict(revision=updated["revision"]), status=409)

    def test_trial_adoption_rechecks_files_even_if_revision_is_unchanged(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            result = self.client.post(f"{self.path}/footage/2?revision={s['revision']}",
                                      files={"file": ("original.mp4", b"LOCAL")})
        self.assertEqual(result.status_code, 200, result.text)
        s = result.json()
        with patch("tools.production.check_clip", fixtures.checked_fixture):
            self.post("/run", dict(revision=s["revision"], settings=s["settings"],
                                   nodes=["quality_check"], scene_indexes=[2]))
            s = self.wait_for_run()
            rev = s["logs"][-1]["revision"]
            trial = self.post(f"/trace/{rev}/trial", dict(revision=s["revision"]))
        self.assertFalse(trial["blockers"])
        filename = s["outputs"]["video_generation"][0]["video_url"].split("//")[1]
        self.assertIn(filename, trial["provenance"]["files"])
        media_path(self.root, self.project, filename).write_bytes(b"OTHER")
        error = self.post("/trials/" + trial["id"] + "/adopt", dict(revision=s["revision"]), status=409)
        self.assertIn("依赖文件", error["detail"])
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])

    def test_waiting_director_recommends_matching_material_without_buying_a_shot(self):
        self.post("/run", self.plan("禁止生成视频，自动导出 MP4")["plan"])
        s = self.wait_for_run("paused")
        state = self.store.get(self.project)
        card = dict(id=uuid4().hex, version=2, name="老宅")
        state["outputs"]["asset_binding"] = [dict(scene_index=2, assets=[card])]
        state["valid"]["asset_binding"] = [2]
        desired, older, missing = self.file(), self.file(), self.file()
        missing.unlink()
        def candidate(path, version=2, duration=6, ratio="9:16"):
            return dict(clip_id=uuid4().hex, duration=duration, action="清晨的老宅", ratio=ratio,
                        video_url="studio-clip://" + path.name, items=[dict(card, version=version)])
        state["asset_clips"] = [candidate(desired), candidate(older, version=1), candidate(missing),
                                candidate(self.file(), ratio="16:9"), candidate(self.file(), duration=4)]
        state = self.store.save(state, "准备已有素材")
        info = SimpleNamespace(width=720, height=1280, duration=6, has_audio=False)
        answered = self.post("/chat", dict(revision=state["revision"], message="还缺哪些原片？"))["project"]
        self.assertIn("已有可选短片", answered["history"][-1]["content"])
        options = answered["review"]["clip_matches"]["2"]
        self.assertEqual(len(options), 2)
        self.assertIn("同版素材", options[0]["reason"])
        with patch("services.studio_choices.inspect_clip", return_value=info):
            choice = self.post("/chat", dict(revision=answered["revision"],
                               message="给第2镜推荐候选短片，从第0.5秒开始，不要重拍"))["adoption"]
            self.assertEqual(choice["clip_id"], state["asset_clips"][0]["clip_id"])
            self.assertEqual(choice["offset"], .5)
            payload = {k: choice[k] for k in ("revision", "scene_index", "clip_id", "offset")}
            result = self.client.post(self.path + "/asset-clips/adopt", json=payload,
                                      headers={"x-studio-confirm": choice["receipt"]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["director_task"]["id"], s["director_task"]["id"])
        self.assertEqual(result.json()["review"]["local_clips"], [2])
        remaining = self.post("/resume-preview", dict(revision=result.json()["revision"]))
        self.assertEqual(remaining["scopes"], {"quality_check": [2]})
        desired.unlink()
        self.assertEqual(self.client.get(self.path).json()["review"]["local_clips"], [])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_match_redistributes_scarce_long_clips_and_rechecks_actual_in_point(self):
        self.submit("先做分镜")
        state = self.store.get(self.project)
        shots = state["outputs"]["storyboard"]
        shots[0]["duration"], shots[1]["duration"] = 4, 6
        card = dict(id=uuid4().hex, name="茶室", version=1)
        state["outputs"]["asset_binding"] = [dict(scene_index=1, assets=[card])]
        state["valid"]["asset_binding"] = [1]
        lengths = {}
        def candidate(name, duration, actual, items):
            path = self.file(data=name.encode())
            lengths[path] = actual
            return dict(clip_id=uuid4().hex, duration=duration, ratio="9:16", action=name,
                        video_url="studio-clip://" + path.name, items=items)
        state["asset_clips"] = [candidate("长片", 7, 7, [card]), candidate("短片", 4, 4, []),
                                *[candidate("时长不足", 7, 3, [card]) for _ in range(3)]]
        rev = self.store.save(state, "准备长短不同的候选片")["revision"]
        def probe(path):
            return SimpleNamespace(width=720, height=1280, duration=lengths[path], has_audio=False)
        with patch("services.studio_choices.inspect_clip", side_effect=probe) as inspect:
            result = self.post("/asset-clips/match", dict(revision=rev, scene_indexes=[1, 2]))
            self.assertEqual([r["source"] for r in result["items"]], ["短片", "长片"])
            self.assertFalse(result["skipped"])
            self.assertEqual(inspect.call_count, len(lengths))
            single = self.post("/chat", dict(revision=rev, message="给第1镜推荐候选短片，从第2秒开始"))
            self.assertEqual(single["adoption"]["source"], "长片")
            self.assertEqual(single["adoption"]["end"], 6)
            self.post("/chat", dict(revision=rev, message="把最新候选短片放到第1镜"), status=422)
        self.assertEqual(self.store.get(self.project)["revision"], rev)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_matching_prioritizes_coverage_then_total_version_matches(self):
        from agents.clip_planning import _allocate
        def weights(scores):
            return {uri: {"count": count} for uri, count in scores.items()}
        choices = {1: weights({"a": 3, "b": 2}), 2: weights({"a": 2, "c": 0}), 3: weights({"b": 1, "c": 1})}
        self.assertEqual(_allocate(choices), {1: "b", 2: "a", 3: "c"})
        choices[4] = weights({"a": 4})
        self.assertEqual(_allocate(choices), {1: "b", 3: "c", 4: "a"})
        choices[1]["d"] = {"count": 0}
        self.assertEqual(_allocate(choices), {1: "d", 2: "c", 3: "b", 4: "a"})

    def test_local_candidates_import_is_atomic_and_checks_file_identity_and_card_scope(self):
        s = self.post("/assets", dict(revision=0, card=dict(name="旧车站", kind="scene", locked=True,
                                                           description="蓝色旧站牌")))
        card, = s["assets"]
        path = f"{self.path}/asset-clips/import?revision={s['revision']}&card_ids={card['id']}"
        shots = [("files", ("first.mp4", b"one")), ("files", ("second.mov", b"two"))]
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)
        wrong = SimpleNamespace(width=1280, height=720, duration=5, has_audio=False)
        folder = self.root / "footage" / self.project
        with patch("services.project_media.inspect_clip", side_effect=[info, wrong]):
            failed = self.client.post(path, files=shots)
        self.assertEqual(failed.status_code, 422)
        self.assertIn("second.mov", failed.text)
        self.assertIn("画幅", failed.text)
        self.assertFalse(list(folder.iterdir()))
        with patch("services.project_media.inspect_clip", return_value=info):
            self.assertEqual(self.client.post(path, files=[shots[0], shots[0]]).status_code, 422)
            self.assertFalse(list(folder.iterdir()))
            self.assertEqual(self.client.post(path + "&card_ids=" + uuid4().hex, files=shots).status_code, 422)
            with patch.object(self.store, "save", side_effect=Conflict("版本已更新")):
                self.assertEqual(self.client.post(path, files=shots).status_code, 409)
            self.assertFalse(list(folder.iterdir()))
            self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
            saved = self.client.post(path, files=shots)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(self.client.post(path, files=shots).status_code, 409)
        latest = saved.json()
        self.assertEqual(latest["revision"], s["revision"] + 1)
        self.assertEqual(latest["outputs"], {})
        self.assertEqual(len(list(folder.iterdir())), 2)
        self.assertEqual([c["action"] for c in latest["asset_clips"]], ["first.mp4", "second.mov"])
        for row in latest["asset_clips"]:
            self.assertEqual(row["card_ids"], [card["id"]])
            self.assertEqual(row["items"][0]["version"], card["version"])
            self.assertEqual(row["source"], "local")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_import_match_and_resume_keep_delivery_and_never_adopt_changed_candidate(self):
        self.post("/run", self.plan("禁止生成视频，自动导出 MP4，先人工审片")["plan"])
        waiting = self.wait_for_run("paused")
        path = f"{self.path}/asset-clips/import?revision={waiting['revision']}"
        info = SimpleNamespace(width=720, height=1280, duration=6.0, has_audio=True)
        files = [("files", ("A.mp4", b"one")), ("files", ("B.mkv", b"two"))]
        with patch("services.project_media.inspect_clip", return_value=info):
            response = self.client.post(path, files=files)
        self.assertEqual(response.status_code, 200, response.text)
        s = response.json()
        self.assertEqual(s["director_task"], waiting["director_task"])
        self.assertEqual(s["run"], waiting["run"])
        self.assertEqual(s["outputs"], waiting["outputs"])
        with patch("services.studio_choices.inspect_clip", return_value=info):
            matched = self.post("/chat", dict(revision=s["revision"], message="给第1、3镜推荐候选短片"))["matches"]
            self.assertEqual([r["scene_index"] for r in matched["items"]], [1, 3])
            items = [{k: r[k] for k in ("scene_index", "clip_id", "receipt")} for r in matched["items"]]
            bad = media_path(self.root, self.project, matched["items"][-1]["video_url"].removeprefix("studio-clip://"))
            original = bad.read_bytes()
            bad.write_bytes(b"xxx")
            action = dict(revision=s["revision"], items=items)
            self.post("/asset-clips/adopt-batch", action, status=422)
            self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
            bad.write_bytes(original)
            adopted = self.post("/asset-clips/adopt-batch", action)
        self.assertEqual(adopted["review"]["local_clips"], [1, 3])
        self.assertEqual(adopted["director_task"]["id"], waiting["director_task"]["id"])
        self.assertEqual(adopted["outputs"]["subtitles"], waiting["outputs"]["subtitles"])
        resume = self.plan("继续未完成的执行", adopted["revision"])
        self.assertEqual(resume["scopes"], {"quality_check": [1, 3]})
        self.assertIn("第 2 镜原片", str(resume["goal"]["blockers"]))
        self.assertIn("人工审片", str(resume["goal"]["blockers"]))
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_batch_recommendations_check_every_file_before_adopting_and_resuming(self):
        s = self.submit("先到剪辑清单")
        shots = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=shots[i-1]["version_id"], clip_in=1, duration=3)
                for i in (3, 1, 3, 2)]
        edited = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts))
        self.post("/run", self.plan("禁止生成视频，自动导出 MP4，人工审片", edited["revision"])["plan"])
        waiting = self.wait_for_run("paused")
        state = self.store.get(self.project)
        state["locks"]["video_generation"] = [2]
        bindings = [{"id": uuid4().hex, "name": name, "version": 2} for name in ["纸鸢", "塔", "石桥"]]
        for row, card in zip(state["outputs"]["asset_binding"], bindings):
            row["assets"] = [card]
        sources = [self.file(data=bytes([n])) for n in range(3)]
        state["asset_clips"] = [dict(clip_id=uuid4().hex, duration=6, ratio="9:16", action=card["name"],
                                     video_url="studio-clip://" + source.name, items=[card])
                                for source, card in zip(sources, bindings)]
        state = self.store.save(state, "候选文件")
        rev = state["revision"]
        probe = SimpleNamespace(width=720, height=1280, duration=6, has_audio=False)
        with patch("services.studio_choices.inspect_clip", return_value=probe):
            result = self.post("/chat", dict(revision=rev, message="自动匹配候选短片补齐缺片，不要重拍"))["matches"]
            self.assertEqual(result["skipped"], [dict(scene_index=2, reason="已锁定")])
            self.assertEqual([item["source"] for item in result["items"]], ["纸鸢", "石桥"])
            self.assertEqual([len(item["cuts"]) for item in result["items"]], [1, 2])
            self.assertEqual(self.store.get(self.project)["revision"], rev)
            items = [{key: item[key] for key in ("scene_index", "clip_id", "receipt")}
                     for item in result["items"]]
            action = "/asset-clips/adopt-batch"
            self.post(action, dict(revision=rev, items=[items[0], items[0]]), status=409)
            sources[2].write_bytes(b"changed")
            self.post(action, dict(revision=rev, items=items), status=409)
            self.assertEqual(self.store.get(self.project)["outputs"]["video_generation"], shots)
            sources[2].write_bytes(bytes([2]))
            saved = self.post(action, dict(revision=rev, items=items))
            self.post(action, dict(revision=rev, items=items), status=409)
            other = self.post("/asset-clips/match", dict(revision=saved["revision"]))
            self.assertFalse(other["items"])
        self.assertEqual(saved["director_task"]["id"], waiting["director_task"]["id"])
        self.assertEqual(saved["outputs"]["voiceover"], waiting["outputs"]["voiceover"])
        self.assertEqual(saved["outputs"]["video_generation"][1], shots[1])
        self.assertEqual(saved["review"]["local_clips"], [1, 3])
        self.assertEqual(saved["valid"]["quality_check"], [2])
        for before, after in zip(cuts, saved["edit_decision"]["cuts"]):
            self.assertEqual(after["clip_in"], before["clip_in"])
            self.assertEqual(after["version_id"], saved["outputs"]["video_generation"][after["scene_index"]-1]["version_id"])
        resume = self.post("/resume-preview", dict(revision=saved["revision"]))
        self.assertEqual(resume["scopes"], {"quality_check": [1,3]})
        self.assertIn("人工审片", str(resume["goal"]["blockers"]))
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_missing_original_batch_translates_repeated_cuts_and_binds_in_point(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=8, has_audio=True, video_index=0)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2):
                response = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}&offset=2",
                                            files={"file": ("original.mp4", f"original{i}".encode())})
                self.assertEqual(response.status_code, 200, response.text)
                s = response.json()
        clips = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=clips[i-1]["version_id"], clip_in=t,
                     duration=2, transition="fade", muted=i == 1) for i, t in [(2, 2), (1, 3), (2, 5)]]
        mix = dict(source=23, narration=105, music=0, duck=True)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts, mix=mix))
        for r in clips:
            media_path(self.root, self.project, r["video_url"].removeprefix("studio-clip://")).unlink()
        self.post("/run", self.plan("自动导出 MP4，不补拍，先人工审片", s["revision"])["plan"])
        waiting = self.wait_for_run("paused")
        state = self.store.get(self.project)
        state["asset_clips"] = [dict(clip_id=uuid4().hex, duration=8, ratio="9:16", action=f"候选{i}",
                                     video_url="studio-clip://" + self.file(data=bytes([i])).name, items=[])
                                for i in range(2)]
        rev = self.store.save(state, "已有候选")["revision"]
        with patch("services.studio_choices.inspect_clip", return_value=info):
            default = self.post("/asset-clips/match", dict(revision=rev))
            self.assertEqual([c["clip_in"] for c in default["items"][1]["edit_changes"]], [0, 3])
            for text in ("自动匹配候选短片，每段从-1秒开始", "自动匹配候选短片，从1秒开始，从2秒开始",
                         "自动匹配候选短片，第1镜从1秒起，第1镜从2秒起",
                         "给第1、2镜匹配候选短片，第3镜从1秒起",
                         "给第1、2镜匹配候选短片，第2镜从-1秒起",
                         "给第1、2镜匹配候选短片，第2镜从0.5秒起取2秒"):
                self.post("/chat", dict(revision=rev, message=text), status=422)
            draft = self.post("/chat", dict(revision=rev, message="给第1、2镜匹配候选短片，每段从第0.5秒开始"))["matches"]
            self.assertEqual([r["offset"] for r in draft["items"]], [.5, .5])
            self.assertEqual([c["clip_in"] for c in draft["items"][1]["edit_changes"]], [.5, 3.5])
            draft = self.post("/chat", dict(revision=rev, message="自动匹配候选短片，第1镜从1秒起，第2镜从2秒起，"
                                            "先人工审片，再导出720p MP4"))["matches"]
            self.assertTrue(draft["delivery"]["require_review"])
            self.assertEqual(draft["delivery"]["resolution"], "720p")
            self.assertEqual([r["offset"] for r in draft["items"]], [1, 2])
            self.assertEqual([c["clip_in"] for c in draft["items"][1]["edit_changes"]], [2, 5])
            self.assertEqual(self.store.get(self.project)["edit_decision"]["cuts"], cuts)
            items = [{k: r[k] for k in ("scene_index", "clip_id", "offset", "receipt")} for r in draft["items"]]
            self.post("/asset-clips/adopt-batch", dict(revision=rev, items=[items[0], dict(items[1], offset=0)]), status=409)
            self.assertEqual(self.store.get(self.project)["revision"], rev)
            saved = self.post("/asset-clips/adopt-batch", dict(revision=rev, items=items))
        self.assertEqual([r["clip_in"] for r in saved["outputs"]["video_generation"]], [1, 2])
        self.assertEqual([c["clip_in"] for c in saved["edit_decision"]["cuts"]], [2, 2, 5])
        self.assertEqual(saved["edit_decision"]["mix"], mix)
        self.assertEqual(saved["outputs"]["voiceover"], waiting["outputs"]["voiceover"])
        self.assertEqual(saved["director_task"]["id"], waiting["director_task"]["id"])
        remaining = self.plan("继续", saved["revision"])
        self.assertTrue(remaining["plan"]["goal"]["require_review"])
        self.assertEqual(remaining["scopes"], {"quality_check": [1, 2]})
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_explicit_repair_targets_current_rejections_and_failures_not_good_or_locked_takes(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=7, has_audio=True, video_index=0)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2, 3):
                res = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}&offset=1",
                                       files={"file": ("old.mp4", f"take{i}".encode())})
                self.assertEqual(res.status_code, 200, res.text)
                s = res.json()
        versions = [v["version_id"] for v in s["outputs"]["video_generation"]]
        cuts = [dict(scene_index=i, version_id=versions[i-1], clip_in=start, duration=2)
                for i, start in [(2, 1), (3, 1), (1, 1), (2, 3.5)]]
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts))
        with patch("services.studio_review.inspect_clip", return_value=info):
            for i, verdict in [(1, "approved"), (2, "rejected")]:
                s = self.post("/review", dict(revision=s["revision"], target="video_generation", scene_index=i,
                                              verdict=verdict, note="手指遮挡" if i == 2 else ""))
        def qc(root, project, row, ratio, *, cuts):
            result = fixtures.checked_fixture(root, project, row, ratio, cuts=cuts)
            if row["scene_index"] == 3:
                result.update(file_status="failed", warnings=["原片解码异常"])
            return result
        with patch("tools.production.check_clip", side_effect=qc):
            self.post("/run", self.plan("禁止生成视频，自动导出 MP4，人工审片", s["revision"])["plan"])
            waiting = self.wait_for_run("paused")
        state = self.store.get(self.project)
        state["asset_clips"] = [dict(clip_id=uuid4().hex, duration=7, ratio="9:16", action=name.decode(),
                                     video_url="studio-clip://" + self.file(data=name).name, items=[])
                                for name in (b"replacement1", b"replacement2", b"take2")]
        revision = self.store.save(state, "已有备选素材")["revision"]
        with patch("services.studio_choices.inspect_clip", return_value=info):
            self.assertFalse(self.post("/asset-clips/match", dict(revision=revision))["items"])
            review = self.post("/chat", dict(revision=revision, message="只给退回的镜头推荐候选短片，不要重拍"))["matches"]
            self.assertEqual(review["target"], "rejected")
            item, = review["items"]
            self.assertEqual(item["scene_index"], 2)
            self.assertIn("手指遮挡", item["issue"])
            self.assertNotEqual(item["source"], "take2")
            self.assertEqual([c["clip_in"] for c in item["edit_changes"]], [0, 2.5])
            failed = self.post("/chat", dict(revision=revision, message="给文件检查失败的镜头匹配候选短片"))["matches"]
            self.assertEqual([c["scene_index"] for c in failed["items"]], [3])
            self.assertIn("解码异常", failed["items"][0]["issue"])
            both = self.post("/asset-clips/match", dict(revision=revision, target="issues"))
            self.assertEqual([c["scene_index"] for c in both["items"]], [2, 3])
            selected = [{k: item[k] for k in ("scene_index", "clip_id", "receipt")}]
            # An unrelated preview may never be upgraded to authorize a replacement.
            for target in ("missing", "issues", "failed"):
                self.post("/asset-clips/adopt-batch", dict(revision=revision, target=target, items=selected), status=409)
            saved = self.post("/asset-clips/adopt-batch", dict(revision=revision, target="rejected", items=selected))
            locked = self.post("/lock", dict(revision=saved["revision"], node="video_generation", scene_index=3, locked=True))
            self.assertFalse(self.post("/asset-clips/match", dict(revision=locked["revision"], target="issues"))["items"])
        self.assertEqual(saved["director_task"]["id"], waiting["director_task"]["id"])
        self.assertEqual(saved["outputs"]["voiceover"], waiting["outputs"]["voiceover"])
        self.assertEqual(saved["valid"]["quality_check"], [1, 3])
        self.assertEqual([c["clip_in"] for c in saved["edit_decision"]["cuts"]], [0, 1, 1, 2.5])
        for i in (0, 2):
            self.assertEqual(saved["outputs"]["video_generation"][i]["version_id"], versions[i])
        self.assertEqual(saved["video_versions"][-1]["review"]["note"], "手指遮挡")
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_new_scoped_memory_applies_before_resuming_and_does_not_block_other_shots(self):
        self.post("/run", self.plan("运行到第 8 步，在第 7 步后暂停")["plan"])
        paused = self.wait_for_run("paused")
        old = self.post("/resume-preview", dict(revision=paused["revision"]))
        self.assertEqual(old["scopes"], {"video_generation": [1, 2, 3]})
        note = "第 2 镜：禁止生成视频，保留清晨光线"
        s = self.post("/chat", dict(revision=paused["revision"], message="记住：" + note))["project"]
        resumed = self.post("/chat", dict(revision=s["revision"], message="继续未完成的执行"))
        self.assertIn("第 2 镜", str(resumed["errors"]))
        self.assertIn("第 1 条项目记忆", str(resumed["errors"]))
        self.assertFalse(resumed["confirmation"])
        self.post("/resume", dict(revision=s["revision"]), status=422)
        self.post("/run", dict(old["plan"], revision=s["revision"]), status=422)
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
        self.assertTrue(s["run"]["edited"])
        self.assertEqual(s["memory_context"][note]["forbidden"], ["video_generation"])
        # Even a directly constructed canvas plan must check the resolved scope.
        debug = dict(revision=s["revision"], nodes=["video_generation"], settings=s["settings"])
        self.assertTrue(self.post("/preview", dict(debug, scene_indexes=[2]))["errors"])
        self.post("/run", dict(debug, scene_indexes=[1]))
        first = self.wait_for_run("paused")
        self.assertEqual(first["valid"]["video_generation"], [1])
        self.assertEqual(first["run"]["id"], paused["run"]["id"])
        removed = self.post("/chat", dict(revision=first["revision"], message="忘记第1条记忆"))["project"]
        clear = self.plan("继续", removed["revision"])
        self.assertEqual(clear["scopes"], {"video_generation": [2, 3]})
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_project_media_opt_out_applies_to_asset_previews_and_dispatch_without_overreading_notes(self):
        from agents.project_review import memory_bans
        for note in ("不要出现地图", "不要图片中的红色字样", "青花瓷上不要图案", "禁止视频里的门打开"):
            self.assertEqual(memory_bans(note), [])
        saved = self.post("/assets", dict(revision=0, card=dict(kind="object", name="茶杯",
                          description="单只青瓷茶杯", locked=True)))
        scoped = self.post("/chat", dict(message="记住第2镜禁止生成视频", revision=saved["revision"]))["project"]
        self.assertEqual(scoped["memory_context"]["第2镜禁止生成视频"]["scene_indexes"], [2])
        req = dict(revision=scoped["revision"], card_ids=[saved["assets"][0]["id"]], action="热茶", duration=5)
        self.assertNotIn("项目记忆", str(self.post("/asset-video/preview", req)["errors"]))
        s = self.post("/chat", dict(message="记住：全片禁止生成图片和视频，优先匹配候选短片",
                                    revision=scoped["revision"]))["project"]
        self.assertEqual(len(s["memory"]), 2)
        img = dict(revision=s["revision"], card_id=req["card_ids"][0], view="正面")
        for operation, payload in (("asset-video", dict(req, revision=s["revision"])), ("asset-image", img)):
            view = self.post(f"/{operation}/preview", payload)
            self.assertIn("第 2 条项目记忆", str(view["errors"]))
            self.assertFalse(view["confirmation"])
            denied = self.post(f"/{operation}/run", payload, status=422)
            self.assertIn("项目记忆", denied["detail"])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_memory_scope_and_director_observations(self):
        s = self.submit("先做分镜")
        note = "第2镜：使用暖色"
        s = self.post("/chat", dict(revision=s["revision"], message="记住：" + note))["project"]
        self.assertEqual(s["memory_context"][note]["scene_indexes"], [2])
        self.post("/chat", dict(revision=s["revision"], message="记住：第9镜：蓝色"), status=422)
        for shot in (1, 2):
            s = self.submit(f"只给第{shot}镜制作首帧", s)
            log = next(row for row in reversed(s["logs"]) if row["node"] == "generate_ref_images")
            trace = self.client.get(self.path + "/trace/" + str(log["revision"])).json()
            self.assertEqual(trace["inputs"]["_memory"], [note] if shot == 2 else [])
        for query, expected in (("查看导演任务进度", "项验收"), ("还缺哪些原片？", "第 1、2、3 镜")):
            s = self.post("/chat", dict(revision=s["revision"], message=query))["project"]
            self.assertIn(expected, s["history"][-1]["content"])
            self.assertEqual(s["logs"][-1], log)
        s = self.post("/chat", dict(revision=s["revision"], message="移除第1条记忆"))["project"]
        self.assertFalse(s["memory_context"])

    def test_project_archive_integrity_and_selection_versions(self):
        s = self.submit("先做分镜")
        draft = dict(name="老宅",kind="scene",locked=True,description="有一座钟楼")
        s = self.post("/assets",dict(revision=s["revision"],card=draft))
        card = s["assets"][0]
        s = self.post("/selections",dict(revision=s["revision"],name="选景",card_ids=[card["id"]],output="script",action="回到故乡"))
        s = self.post("/assets",dict(revision=s["revision"],card=dict(draft,id=card["id"],description="雨天的老宅")))
        result = self.client.get(self.path + "/selections/" + s["selections"][0]["id"]).json()
        self.assertIn("v1",str(result["notes"]))
        bundle = self.client.get(self.path + "/bundle?revision=" + str(s["revision"]))
        self.assertEqual(bundle.status_code,200)
        api = "/studio/projects/import"
        restored = self.client.post(api,files={"file": ("project.zip", bundle.content)})
        self.assertEqual(restored.status_code,200,restored.text)
        cloned = restored.json()
        self.assertNotEqual(cloned["id"], s["id"])
        self.assertIsNone(cloned["run"])
        self.assertEqual(cloned["selections"], s["selections"])
        self.assertEqual(cloned["outputs"],s["outputs"])
        invalid = io.BytesIO(bundle.content)
        with ZipFile(invalid,"a") as z:
            z.writestr("../unexpected.txt", b"no")
        self.assertEqual(self.client.post(api,files={"file": ("fault.zip", invalid.getvalue())}).status_code,422)
        self.assertEqual(len(self.client.get("/studio").json()["projects"]),2)

    def test_history_and_bundle_reject_same_size_changes_to_reviewed_take(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=5, has_audio=False)

        def upload(state, content):
            response = self.client.post(f"{self.path}/footage/2?revision={state['revision']}",
                                        files={"file": ("take.mp4", content)})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        with patch("services.project_media.inspect_clip", return_value=info), \
                patch("services.studio_review.inspect_clip", return_value=info):
            first = upload(s, b"first")
            checked = self.post("/review", dict(revision=first["revision"], target="video_generation",
                                                scene_index=2, verdict="approved"))
            s = upload(checked, b"other")
        old, = s["video_versions"]
        key = old["video_url"].removeprefix("studio-clip://")
        file = media_path(self.root, self.project, key)
        route = self.path + "/bundle?revision=" + str(s["revision"])
        valid = self.client.get(route)
        self.assertEqual(valid.status_code, 200)
        file.write_bytes(b"wrong")
        pick = dict(revision=s["revision"], scene_index=2, version_id=old["version_id"])
        self.post("/video-version", pick, status=422)
        damaged = self.client.get(route)
        self.assertEqual(damaged.status_code, 422)
        self.assertIn("第 2 镜", damaged.json()["detail"])
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])

        # A freshly calculated ZIP index cannot override the pinned version.
        renamed = io.BytesIO()
        name = "footage/" + key
        with ZipFile(io.BytesIO(valid.content)) as source, ZipFile(renamed, "w") as target:
            meta = json.loads(source.read("studio.json"))
            meta["files"][name]["sha256"] = hashlib.sha256(b"wrong").hexdigest()
            target.writestr("studio.json", json.dumps(meta))
            for item in meta["files"]:
                target.writestr(item, b"wrong" if item == name else source.read(item))
        restore = self.client.post("/studio/projects/import", files={"file": ("old.zip", renamed.getvalue())})
        self.assertEqual(restore.status_code, 422)
        self.assertEqual(len(self.client.get("/studio").json()["projects"]), 1)
        file.write_bytes(b"first")
        restored = self.post("/video-version", pick)
        self.assertEqual(restored["outputs"]["video_generation"][0]["review"], old["review"])

    def test_edit_only_uses_selected_clips_duplicate_references_and_caption_offsets(self):
        s = self.submit("自动完成整片")
        take = s["outputs"]["video_generation"][1]
        item = dict(scene_index=2, version_id=take["version_id"], clip_in=1, duration=2)
        bad = dict(revision=s["revision"], cuts=[dict(item, clip_in=4)])
        self.post("/edit-decision", bad, status=422)
        s = self.post("/edit-decision", dict(revision=s["revision"],cuts=[item,dict(item,clip_in=3)]))
        self.assertEqual(s["status"]["timeline"],"stale")
        plan = dict(nodes=["quality_check","voiceover","subtitles","timeline","video_integration"], reuse_valid=True,
                    settings=s["settings"], revision=s["revision"], goal=dict(deliverable="manifest"))
        preview = self.post("/preview",plan)
        self.assertEqual(preview["scopes"],dict(timeline=[0],video_integration=[0]))
        self.post("/run",plan)
        result = self.wait_for_run()
        self.assertEqual([r["scene_index"] for r in result["outputs"]["timeline"]],[2,2])
        self.assertEqual(result["outputs"]["video_integration"]["duration"],4)
        self.assertIn("00:00:02,000 --> 00:00:04,000",self.client.get(self.path + "/subtitles.srt").text)
        self.post("/run",dict(nodes=["video_generation"],scene_indexes=[2],settings=result["settings"],revision=result["revision"]))
        newer = self.wait_for_run()
        stale = self.post("/preview",dict(plan, revision=newer["revision"]))
        self.assertIn("版本已变更",str(stale["errors"]))

    def test_rehearsal_is_local_read_only_and_never_widens_an_empty_selection(self):
        self.post("/chat", dict(message="预演全片", revision=0), status=422)
        s = self.submit("先做分镜")
        revision = s["revision"]
        for message, selection, ids in (("预演时间线", [], []), ("预演选中的镜头", [2], [2]),
                                        ("先预演第一、三镜", [2], [1, 3])):
            reply = self.post("/chat", dict(revision=revision, message=message, selected_shots=selection))
            self.assertEqual(reply, {"rehearsal": {"revision": revision, "scene_indexes": ids}})
        for message in ("试看选中镜头", "预演第4镜", "预演第0镜"):
            self.post("/chat", dict(revision=revision, message=message), status=422)
        self.assertEqual(self.store.get(self.project)["revision"], revision)
        self.assertNotIn("video_generation", self.store.get(self.project)["outputs"])

    def test_editorial_delivery_is_replanned_after_save_and_preserves_the_waiting_goal(self):
        s = self.submit("先到剪辑清单")
        message = "按第3、1、3镜的顺序剪辑，每段取前2秒，自动配音，先人工审片，再导出720p MP4"
        draft = self.post("/chat", dict(revision=s["revision"], message=message,
                                       goal_limits={"videos": 0, "images": 0}))["edit_proposal"]
        self.assertEqual(self.store.get(self.project)["revision"], s["revision"])
        self.assertEqual(draft["instruction"], message)
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "cuts", "mix", "instruction")})
        self.post("/delivery-preview", dict(revision=s["revision"], delivery=draft["delivery"]), status=409)
        preview = self.post("/delivery-preview", dict(revision=saved["revision"], delivery=draft["delivery"]))
        self.assertFalse(preview["real_media"] or preview["errors"])
        self.assertEqual(preview["plan"]["nodes"], self.nodes[8:])
        self.assertEqual(preview["plan"]["export_mode"], "narration")
        self.assertEqual(preview["plan"]["export_resolution"], "720p")
        self.assertEqual(preview["plan"]["goal_limits"]["videos"], 0)
        self.assertTrue(preview["goal"]["require_review"])
        self.assertEqual(preview["goal"]["blockers"], ["等待导入或采用第 1、3 镜原片"])
        self.post("/run", preview["plan"])
        paused = self.wait_for_run("paused")
        rough = self.post("/chat", dict(revision=paused["revision"], message="自动粗剪到5秒，再导出MP4"))["edit_proposal"]
        updated = self.post("/edit-decision", {k: rough[k] for k in ("revision", "cuts", "mix", "instruction")})
        follow = self.post("/delivery-preview", dict(revision=updated["revision"], delivery=rough["delivery"]))
        self.assertEqual(follow["plan"]["resume_id"], paused["run"]["id"])
        self.assertEqual(follow["plan"]["export_resolution"], "720p")
        self.assertTrue(follow["goal"]["require_review"])
        self.assertEqual(follow["plan"]["goal_limits"]["videos"], 0)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_clip_handoff_checks_only_confirmed_media_and_keeps_manual_voice_gate(self):
        s = self.submit("先做分镜")
        info = SimpleNamespace(width=720, height=1280, duration=6., has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            state = self.client.post(f"{self.path}/asset-clips/import?revision={s['revision']}",
                                     files=[("files", ("a.mp4", b"one")), ("files", ("b.mp4", b"two"))]).json()
        revision = state["revision"]
        with patch("services.studio_choices.inspect_clip", return_value=info):
            single = self.post("/chat", dict(revision=revision, message="把最新候选短片放到第2镜，再导出1080p MP4"))
            self.assertEqual(single["adoption"]["delivery"]["resolution"], "1080p")
            self.assertFalse(single["manifest"])
            manifest = self.post("/chat", dict(revision=revision, message="匹配候选短片补齐缺片，先看剪辑清单，暂不导出MP4"))
            self.assertEqual(manifest["matches"]["delivery"]["deliverable"], "manifest")
            batch = self.post("/chat", dict(revision=revision,
                              message="自动匹配候选短片补齐缺片，旁白先试听定版，先人工审片，再导出MP4"))["matches"]
            self.assertEqual(len(batch["items"]), 2)
            item = batch["items"][0]
            adopted = self.post("/asset-clips/adopt-batch", dict(revision=revision,
                                items=[{k: item[k] for k in ("scene_index", "clip_id", "receipt")}]))
        preview = self.post("/delivery-preview", dict(revision=adopted["revision"], delivery=batch["delivery"]))
        self.assertFalse(preview["errors"] or preview["real_media"])
        self.assertTrue(preview["plan"]["local_speech"] and preview["goal"]["require_voice_review"])
        self.assertEqual(preview["scopes"]["quality_check"], [item["scene_index"]])
        self.assertNotIn("video_integration", preview["scopes"])
        self.assertIn("人工审片", str(preview["goal"]["blockers"]))
        self.assertEqual(self.store.get(self.project)["revision"], adopted["revision"])

    def test_delivery_handoff_does_not_infer_export_from_prohibitions_or_drop_constraints(self):
        s = self.submit("先到剪辑清单")
        rev = s["revision"]
        plain = self.post("/chat", dict(revision=rev, message="自动粗剪到8秒，不导出MP4"))
        self.assertNotIn("delivery", plain["edit_proposal"])
        for clause in ("先看剪辑清单，再导出MP4", "先人工审片再导出8K MP4", "先试听定版，保留原声，导出MP4"):
            self.post("/chat", dict(revision=rev, message="自动粗剪到8秒，" + clause), status=422)
        self.assertEqual(self.store.get(self.project)["revision"], rev)

    def test_director_drafts_a_cut_without_mutating_or_submitting(self):
        original = self.submit("自动完成整片")
        revision = original["revision"]
        command = "按第3镜、第1镜、第3镜的顺序剪辑，每段取前2秒，淡入淡出，先给我看剪辑清单"
        draft = self.post("/chat", dict(revision=revision, message=command))["edit_proposal"]
        self.assertTrue(draft["simulated"] and draft["manifest"])
        self.assertEqual([c["scene_index"] for c in draft["cuts"]], [3, 1, 3])
        self.assertEqual(draft["cuts"][0]["version_id"], original["outputs"]["video_generation"][2]["version_id"])
        self.assertTrue(all(c["transition"] == "fade" and c["duration"] == 2 for c in draft["cuts"]))
        self.assertEqual(self.client.get(self.path).json()["revision"], revision)
        for message in ("剪辑顺序：2、1、4", "只剪第2镜，从第4秒开始取3秒", "剪辑顺序：2、1，每段0秒"):
            self.post("/chat", dict(revision=revision, message=message), status=422)
        saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "cuts", "mix", "instruction")})
        self.assertEqual(saved["outputs"], original["outputs"])
        self.assertEqual(saved["history"][-2]["content"], command)
        self.assertFalse(saved["valid"]["timeline"])
        self.assertEqual(saved["valid"]["video_generation"], [1, 2, 3])
        change = self.post("/chat", dict(revision=saved["revision"], message="把第1镜放到开头"))["edit_proposal"]
        self.assertEqual([c["scene_index"] for c in change["cuts"]], [1, 3, 3])
        self.assertEqual(change["cuts"][0]["transition"], "fade")
        self.post("/chat", dict(revision=saved["revision"], message="把第3镜移到结尾"), status=422)
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_rough_cut_preserves_approved_audio_and_saved_decisions_without_extending_shots(self):
        s = self.submit("自动完成整片")
        shots = s["outputs"]["storyboard"]
        shots[0]["dialogue_or_voiceover"] = "沿着小路向前"
        shots[1].update(dialogue_or_voiceover="", caption="街灯照亮了河边的旧房子，最后一班车驶入夜色里。")
        s = self.post("/edit/storyboard", dict(revision=s["revision"], value=shots))

        def speak(cues, target):
            with wave.open(str(target), "wb") as wav:
                wav.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x10\x00" * (22050 * 3) + b"\x00\x00" * (22050 * 2))
            return target

        with patch("services.project_media.synthesize_narration", side_effect=speak):
            s = self.submit("试听第 1 镜的旁白", s)
        s = self.post("/review", dict(revision=s["revision"], target="voiceover", scene_index=1, verdict="approved"))
        clips = s["outputs"]["video_generation"]
        cuts = [dict(scene_index=i, version_id=clips[i-1]["version_id"], clip_in=start,
                     duration=length, transition=style, muted=n == 1)
                for n, (i, start, length, style) in enumerate([(2, 1, 3, "fade"), (1, 0, 5, "cut"), (2, 2, 2, "cut")])]
        mix = dict(source=20, narration=90, music=0, duck=True)
        s = self.post("/edit-decision", dict(revision=s["revision"], cuts=cuts, mix=mix))
        rev = s["revision"]
        command = "自动粗剪到 5.237 秒，保留定版旁白，先看剪辑清单"
        with patch("services.project_media.synthesize_narration") as synth, \
                patch("services.project_media.render_local") as render:
            draft = self.post("/chat", dict(revision=rev, message=command))["edit_proposal"]
            self.assertTrue(draft["simulated"] and draft["manifest"])
            self.assertEqual(draft["timing"]["protected_voices"], [1])
            self.assertEqual(draft["timing"]["minimum"], 3.4)
            self.assertEqual(draft["timing"]["reading_warnings"], [2])
            self.assertEqual(draft["mix"], mix)
            self.assertEqual(sum(round(c["duration"] * 1000) for c in draft["cuts"]), 5237)
            self.assertGreaterEqual(draft["cuts"][1]["duration"], 3)
            for old, new in zip(cuts, draft["cuts"]):
                self.assertEqual(old, dict(new, duration=old["duration"]))
                self.assertLessEqual(new["duration"], old["duration"])
            via_desk = self.post("/rough-cut", dict(revision=rev, seconds=5.237))
            self.assertEqual(via_desk["cuts"], draft["cuts"])
            for seconds in (3.399, 10.001, 1.0001):
                self.post("/rough-cut", dict(revision=rev, seconds=seconds), status=422)
            self.post("/rough-cut", dict(revision=rev-1, seconds=4), status=409)
            self.post("/chat", dict(revision=rev, message="只用现有原片自动粗剪到5秒"), status=422)
            self.assertEqual(self.store.get(self.project)["revision"], rev)
            saved = self.post("/edit-decision", {k: draft[k] for k in ("revision", "cuts", "mix", "instruction")})
            self.assertEqual(saved["voice_approvals"], s["voice_approvals"])
            self.assertEqual(saved["outputs"]["video_generation"], clips)
            synth.assert_not_called()
            render.assert_not_called()
        result = self.submit("先看剪辑清单，不生成图片和视频", saved)
        self.assertEqual(result["outputs"]["video_integration"]["duration"], 5.237)
        self.assertEqual(result["outputs"]["timeline"][1]["voice_approval"], s["voice_approvals"]["1"])
        self.assertEqual(result["valid"]["video_generation"], [1, 2, 3])
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    def test_rough_cut_will_not_drop_missing_or_rejected_originals(self):
        s = self.submit("先做分镜")
        command = "把现有原片自动剪成九秒"
        self.post("/chat", dict(revision=s["revision"], message=command), status=422)
        info = SimpleNamespace(width=720, height=1280, duration=6, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            for i in (1, 2, 3):
                res = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}&offset=1",
                                       files={"file": ("clip.mp4", str(i).encode())})
                self.assertEqual(res.status_code, 200, res.text)
                s = res.json()
        draft = self.post("/chat", dict(revision=s["revision"], message=command))["edit_proposal"]
        self.assertFalse(draft["simulated"])
        self.assertEqual([c["clip_in"] for c in draft["cuts"]], [1, 1, 1])
        self.assertEqual(sum(round(c["duration"] * 1000) for c in draft["cuts"]), 9000)
        s = self.post("/review", dict(revision=s["revision"], target="video_generation", scene_index=3,
                                     verdict="rejected", note="人物不一致"))
        failure = self.post("/rough-cut", dict(revision=s["revision"], seconds=9), status=422)
        self.assertIn("第 3 镜", str(failure))
        self.assertNotIn("edit_decision", self.store.get(self.project))
        self.assertFalse(self.client.get(self.path + "/usage").json()["operations"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "local FFmpeg required")
    def test_local_cut_approval_mix_and_portable_media(self):
        # A one-second local test signal. No model, paid request or generated footage.
        from services.local_edit import inspect_clip
        from services.studio_review import check_clip
        from services.project_media import _voice_bed
        self.post("/run", dict(revision=0, nodes=list(DEPS)[:5], settings=dict(scene_count=2, duration_seconds=2,
                                                                            ratio="16:9")))
        s = self.wait_for_run()
        shots = s["outputs"]["storyboard"]
        shots[0].update(dialogue_or_voiceover="早",caption="早")
        shots[1].update(dialogue_or_voiceover="",caption="字幕二")
        s = self.post("/edit/storyboard",dict(revision=s["revision"],value=shots))
        source = self.root / "fixture.mp4"
        ffmpeg("-f","lavfi","-i","color=black:size=160x90:rate=30:duration=1",
               "-f","lavfi","-i","sine=frequency=440:duration=1","-c:v","mpeg4","-c:a","aac",str(source))
        for i in (1,2):
            res = self.client.post(f"{self.path}/footage/{i}?revision={s['revision']}",
                                   files={"file":("local.mp4",source.read_bytes())})
            self.assertEqual(res.status_code,200,res.text)
            s = res.json()
        checked = check_clip(self.root,self.project,s["outputs"]["video_generation"][0],"16:9")
        self.assertEqual(checked["file_status"],"passed",checked)
        self.assertTrue(any("黑帧" in warning for warning in checked["warnings"]),checked)
        self.assertEqual(checked["visual_check"],"未检查画面")
        wav = self.root / "voice.wav"
        ffmpeg("-f","lavfi","-i","sine=frequency=660:duration=1","-ar","22050","-ac","1",str(wav))
        def fixed_voice(cues, target):
            target.write_bytes(wav.read_bytes())
            return target
        with patch("services.project_media.synthesize_narration",side_effect=fixed_voice):
            s = self.submit("试听第1镜的旁白",s)
        v = s["outputs"]["voiceover"][0]
        self.assertEqual(s["director_task"]["status"],"completed")
        s = self.post("/review",dict(revision=s["revision"], target="voiceover",scene_index=1,verdict="approved"))
        approved = s["voice_approvals"]["1"]
        self.assertEqual(approved["sha256"],hashlib.sha256(wav.read_bytes()).hexdigest())
        approved_url = v["audio_url"]
        spoken = [dict(scene_index=1,text="早",audio=approved_url,take=approved,start=0,end=1)]
        bed = _voice_bed(self.root,self.project,spoken,self.root / "approved.wav")
        with wave.open(str(wav)) as a, wave.open(str(bed)) as b:
            self.assertEqual(a.readframes(a.getnframes()),b.readframes(b.getnframes()))
        shots[1]["caption"] = "只改字幕"
        s = self.post("/edit/storyboard",dict(revision=s["revision"],value=shots))
        music = self.client.post(f"{self.path}/music?revision={s['revision']}&mixing=true",files={"file":("m.wav",wav.read_bytes())})
        self.assertEqual(music.status_code,200,music.text)
        s = music.json()
        cuts = [dict(scene_index=r["scene_index"],version_id=r["version_id"],clip_in=0,duration=1,transition="fade")
                for r in reversed(s["outputs"]["video_generation"])]
        mix = dict(source=30,narration=90,music=20,duck=True)
        s = self.post("/edit-decision",dict(revision=s["revision"],cuts=cuts,mix=mix))
        goal = dict(deliverable="mp4",require_review=True,forbidden=["video_generation","generate_ref_images"])
        plan = dict(revision=s["revision"], nodes=list(DEPS)[8:], settings=s["settings"], reuse_valid=True,
                    export_resolution="480p", export_mode="narration",goal=goal)
        preview = self.post("/preview",plan)
        self.assertIn("人工审片",str(preview["goal"]["blockers"]))
        with patch("services.project_media.synthesize_narration",side_effect=AssertionError("must reuse confirmed WAV")):
            self.post("/run",plan)
            s = self.wait_for_run("paused")
            for i in (1,2):
                s = self.post("/review",dict(revision=s["revision"],target="video_generation",scene_index=i,verdict="approved"))
            rest = self.post("/resume-preview",dict(revision=s["revision"]))
            self.assertEqual(rest["errors"],[])
            self.assertEqual(rest["scopes"]["quality_check"],[1,2])
            self.assertNotIn("voiceover",rest["scopes"])
            self.post("/run",rest["plan"])
            s = self.wait_for_run()
        self.assertEqual(s["director_task"]["status"],"completed")
        delivered=s["outputs"]["video_integration"]
        self.assertEqual(delivered["tracks"][1]["voice_approval"]["sha256"],approved["sha256"])
        self.assertEqual(delivered["mix"],mix)
        self.assertTrue(inspect_clip(media_path(self.root,self.project,delivered["video_key"])).has_audio)
        self.assertEqual(s["outputs"]["asset_management"]["acceptance"]["status"],"unchecked")
        s = self.post("/review",dict(revision=s["revision"],target="video_integration",scene_index=0,verdict="approved"))
        self.assertEqual(s["outputs"]["asset_management"]["acceptance"]["status"],"approved")
        bundle = self.client.get(self.path + "/bundle?revision=" + str(s["revision"]))
        self.assertEqual(bundle.status_code,200)
        clone = self.client.post("/studio/projects/import",files={"file":("backup.zip",bundle.content)})
        self.assertEqual(clone.status_code,200,clone.text)
        copied = media_path(self.root,clone.json()["id"],delivered["video_key"])
        self.assertEqual(hashlib.sha256(copied.read_bytes()).hexdigest(),delivered["sha256"])
        media_path(self.root,self.project,approved_url.split("//")[1]).write_bytes(b"changed")
        reopened = self.client.get(self.path).json()
        self.assertEqual(reopened["review"]["missing_speech"], [1])
        self.assertEqual(reopened["status"]["video_integration"], "success")
        redo = self.post("/preview", dict(revision=s["revision"], settings=s["settings"], reuse_valid=True,
                                          nodes=["voiceover"], scene_indexes=[1], local_speech=True))
        self.assertEqual(redo["scopes"], {"voiceover": [1]})
        blocked = self.post("/preview",dict(plan, revision=s["revision"]))
        self.assertIn("WAV",str(blocked["errors"]))
