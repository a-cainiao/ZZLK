"""Canvas HTTP contract. Provider calls use isolated fixtures, never external traffic."""
from __future__ import annotations

import base64
import io
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def card(kind, **values):
    return {"id": uuid4().hex, "kind": kind, "title": "镜头" + kind, **values}


def link(src, dst, asset=None):
    return {"source": src["id"], "target": dst["id"], "asset_id": asset and asset["id"]}


class CanvasCase(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, dict(
            STUDIO_DB=str(root / "startup.sqlite3"), STUDIO_ENABLE_REAL_MEDIA="false",
            PYTHON_DOTENV_DISABLED="1", STUDIO_MEMORY_ONLY="1", MEDIA_PROVIDER="mock", CANVAS_COMFY_ENABLED="0",
        )))
        from api import studio, canvas
        from harness.studio import Harness
        from services.studio_store import StudioStore
        from settings import AppSettings
        self.studio = Harness(StudioStore(root / "case.sqlite3"))
        self.enterContext(patch.object(studio, "studio", self.studio))
        self.enterContext(patch("services.media.get_settings", return_value=AppSettings()))
        self.enterContext(patch("services.studio_generation.get_settings", return_value=AppSettings()))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("unexpected connection")))
        self.addCleanup(self.studio._workers.shutdown)
        self.addCleanup(self.studio._tools.shutdown)
        app = FastAPI()
        app.include_router(studio.router)
        app.include_router(canvas.router)
        self.client = self.enterContext(TestClient(app))
        self.project = self.client.post("/studio/projects", json={"title": "自由项目"}).json()["id"]
        self.base = "/studio/projects/" + self.project
        self.path = self.base + "/canvas"
        self.rev = {"revision": 0, "layout_revision": 0}

    def upload(self, node, name="a.png", data=PNG):
        result = self.client.post(self.path + "/media", params={"node_id": node["id"]},
                                  files={"file": (name, data)})
        self.assertEqual(result.status_code, 200, result.text)
        node["asset_id"] = result.json()["id"]
        return result.json()

    def save(self, nodes, edges, expected=200, *, cuts=None):
        doc = {"title": "自由画布", "nodes": nodes, "edges": edges, "cuts": cuts or []}
        layout = {"positions": {n["id"]: {"x": 50 + i * 70, "y": 20} for i, n in enumerate(nodes)}}
        res = self.client.patch(self.path, json={**self.rev, "document": doc, "layout": layout})
        self.assertEqual(res.status_code, expected, res.text)
        if expected == 200:
            self.rev = res.json()
        return res.json()

    def preview(self, node, real=False, status=200):
        request = dict(node_id=node["id"], revision=self.rev["revision"], request_id=uuid4().hex, real=real)
        result = self.client.post(self.path + "/preview", json=request)
        self.assertEqual(result.status_code, status, result.text)
        return request, result.json()

    def dispatch(self, request, preview, status=200):
        result = self.client.post(self.path + "/run", json=request,
                                  headers={"X-Studio-Confirm": preview["confirmation"]})
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def wait(self, status="success"):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            data = self.client.get(self.path + "/history").json()
            if data["runs"] and data["runs"][0]["status"] != "running" and not self.studio.runtime.active(self.project):
                self.assertEqual(data["runs"][0]["status"], status, data["runs"])
                return data
            time.sleep(.015)
        self.fail("Canvas dispatch did not settle")


class CanvasTests(CanvasCase):
    def test_template_keeps_wires_not_media_or_execution_and_roundtrips(self):
        photo, target = card("image"), card("video", prompt="推进")
        workflow = dict(id=uuid4().hex, title="远山", nodes=[photo, target], edges=[link(photo, target)],
                        positions={photo["id"]: dict(x=200, y=0), target["id"]: dict(x=790, y=30)})

        def submit(template):
            return self.client.patch(self.path, json=dict(**self.rev, layout={}, document=dict(
                title="空白", templates=[template])))

        for wrong in (dict(edges=[link(target, photo)]), dict(edges=[link(photo, target, {"id": uuid4().hex})]),
                      dict(nodes=[{**photo, "asset_id": uuid4().hex}, target]), dict(positions={}),
                      dict(confirmation="not allowed"), dict(templates=[workflow]), dict(cuts=[])):
            self.assertEqual(submit({**workflow, **wrong}).status_code, 422)
        self.assertEqual(submit(workflow).status_code, 200)
        data = self.client.get(self.path).json()
        self.assertFalse(data["runs"] or data["assets"] or data["document"]["nodes"])
        package = self.client.get(self.base + "/bundle?revision=0")
        restored = self.client.post("/studio/projects/import", files={"file": ("test.zip", package.content)})
        self.assertEqual(restored.status_code, 200, restored.text)
        result = self.client.get("/studio/projects/" + restored.json()["id"] + "/canvas").json()
        self.assertEqual(result["document"]["templates"], data["document"]["templates"])

    def test_dag_scope_and_atomic_layout_revision(self):
        a, b, c = card("image"), card("image"), card("video")
        self.save([a, b], [link(a, b), link(b, a)], 422)
        self.save([a, b], [link(a, b), link(a, b)], 422)
        self.save([a, c], [link(c, a)], 422)
        self.save([a, a], [], 422)
        self.save([a, c], [link(a, c, {"id": uuid4().hex})], 422)
        self.save([a, c], [link(a, c)])
        self.preview(c, status=422)
        layout = self.client.get(self.path).json()["layout"]
        layout["viewport"] = {"x": -33, "y": 44, "zoom": 0.81}
        response = self.client.patch(self.path + "/layout", json={**self.rev, "layout": layout})
        self.assertEqual(response.json(), {"revision": 1, "layout_revision": 2})
        self.save([a], [], 409)
        self.assertEqual(self.client.get(self.path).json()["layout"], layout)
        self.assertEqual(self.studio.store.get(self.project)["revision"], 0)

    def test_tool_catalog_caps_and_isolated_new_entry(self):
        project = self.client.post("/studio/canvases", json={}).json()["id"]
        self.assertNotEqual(project, self.project)
        self.assertEqual(self.client.get("/studio/canvases").json()[0]["id"], project)
        blank = self.client.get("/studio/projects/" + project + "/canvas").json()
        self.assertEqual(blank["document"], dict(schema_version=1, title="未命名画布", nodes=[], edges=[], groups={},
                                               cuts=[], templates=[]))
        tools = {t["id"]: t for t in self.client.get("/studio/canvas-tools").json()}
        self.assertEqual(tools["video.frame"]["inputs"], {"video": 1})
        self.assertEqual(tools["video.frame"]["parameters"]["seconds"]["minimum"], 0)
        photo, v1, v2 = card("image"), card("video"), card("video")
        still = card("image", tool="video.frame", params={"seconds": .4})
        self.save([photo, still], [link(photo, still)], 422)
        self.save([v1, v2, still], [link(v1, still), link(v2, still)], 422)
        self.save([v1, still], [link(v1, still), link(still, v1)], 422)
        for patch_ in ({"tool": "unregistered"}, {"kind": "video"}, {"tool_version": 2},
                       {"params": {"seconds": -1}}, {"params": {"url": "localhost"}}):
            self.save([{**still, **patch_}], [], 422)
        self.save([v1, still], [link(v1, still)])
        self.preview(still, status=422)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "local video tools not installed")
    def test_ffmpeg_still_to_video_and_portable_provenance(self):
        movie = self.studio.store.path.parent / "source.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=12", "-t", "1", "-c:v", "mpeg4", str(movie)],
                       check=True, timeout=30)
        video, out = card("video"), card("video", prompt="向前")
        still = card("image", tool="video.frame", params={"seconds": .25})
        clip = self.upload(video, "sample.mp4", movie.read_bytes())
        edges = [link(video, still, clip), link(still, out)]
        self.save([video, still, out], edges)
        self.preview(still, real=True, status=422)
        request, quote = self.preview(still)
        self.assertEqual(quote["inputs"], [clip["id"]])
        self.assertNotIn("references", quote)
        with patch("services.canvas_generation.get_media_service", side_effect=AssertionError("model call")):
            self.dispatch(request, quote)
            img = self.wait()["assets"][-1]
        self.assertEqual(img["origin"], "local")
        self.assertEqual(img["params"]["seconds"], .25)
        picture = self.client.get(self.path + "/media/" + img["id"]).content
        self.assertEqual(picture[:2], bytes([255, 216]))
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])
        still["asset_id"] = img["id"]
        edges[1] = link(still, out, img)
        self.save([video, still, out], edges)
        self.assertEqual(self.preview(out)[1]["inputs"], [img["id"]])
        package = self.client.get(self.base + "/bundle?revision=0")
        restored = self.client.post("/studio/projects/import", files={"file": ("sample.zip", package.content)})
        self.assertEqual(restored.status_code, 200, restored.text)
        other = "/studio/projects/" + restored.json()["id"] + "/canvas"
        self.assertEqual(self.client.get(other + "/media/" + img["id"]).content, picture)
        self.assertEqual(self.client.get(other).json()["assets"][-1]["inputs"], [clip["id"]])
        still["params"]["seconds"] = 1.3
        self.save([video, still, out], edges)
        self.preview(still, status=422)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_local_trimming_rotation_and_crop_compose_without_studio_mutation(self):
        movie = self.studio.store.path.parent / "sample.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
                        "-t", "3", "-an", "-c:v", "mpeg4", str(movie)], check=True, timeout=30)
        video = card("video")
        clip = self.upload(video, "sample.mp4", movie.read_bytes())
        nodes, edges = [video], []
        for kind, tool, params in [
            ("video", "video.trim", {"start": .5, "length": 2}),
            ("image", "video.frame", {"seconds": .2}),
            ("image", "image.rotate", {"turn": "逆时针 90°"}),
            ("image", "image.crop", {"aspect": "1:1", "anchor": "靠下"}),
        ]:
            node = card(kind, tool=tool, params=params)
            edges.append(link(nodes[-1], node, clip))
            nodes.append(node)
            self.save(nodes, edges)
            self.preview(node, real=True, status=422)
            self.dispatch(*self.preview(node))
            outputs = self.wait()["assets"]
            clip = outputs[-1]
            node["asset_id"] = clip["id"]
            self.assertEqual(clip["inputs"], [outputs[-2]["id"]])
            self.assertEqual(clip["origin"], "local")
        self.assertAlmostEqual(outputs[1]["duration"], 2, delta=.05)
        self.assertEqual(outputs[3]["size"], "180×320")
        self.assertEqual(outputs[4]["size"], "180×180")
        self.assertEqual(self.client.get(self.path + "/media/" + outputs[0]["id"]).content, movie.read_bytes())
        self.assertEqual(self.client.get(self.path).json()["project_revision"], 0)
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])
        nodes[1]["params"]["start"] = 2.5
        self.save(nodes, edges)
        self.preview(nodes[1], status=422)

    def test_branch_preview_pins_input_replay_is_idempotent(self):
        text = card("text", prompt="山间薄雾")
        image, a, b = card("image"), card("video", prompt="向前推进"), card("video", prompt="固定")
        asset = self.upload(image)
        edges = [link(text, a), link(image, a, asset), link(image, b, asset)]
        self.save([text, image, a, b], edges)
        request, preview = self.preview(a)
        self.assertEqual(preview["prompt"], "山间薄雾\n\n向前推进")
        self.assertEqual(preview["inputs"], [asset["id"]])
        self.assertEqual(preview["errors"], [])
        self.dispatch({**request, "node_id": b["id"]}, preview, 422)
        self.dispatch(request, {"confirmation": ""}, 422)
        self.dispatch(request, preview)
        self.dispatch(request, preview)
        data = self.wait()
        self.assertEqual(len(data["assets"]), 2)
        self.assertEqual(data["assets"][-1]["origin"], "mock")
        self.assertEqual(data["assets"][-1]["node_id"], a["id"])
        self.assertEqual(self.client.get(self.path + "/media/" + request["request_id"]).status_code, 404)
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])
        self.dispatch(*self.preview(b))
        self.wait()
        self.dispatch(*self.preview(b))
        self.assertEqual(len(self.wait()["assets"]), 4)
        self.assertEqual(self.studio.store.get(self.project)["outputs"], {})
        self.assertEqual(self.studio.store.get(self.project)["revision"], 0)
        stale = self.preview(a)
        text["prompt"] = "改成日落"
        self.save([text, image, a, b], edges)
        self.dispatch(*stale, 409)

    def test_real_disabled_and_mock_never_becomes_input_to_paid_request(self):
        image, video = card("image", prompt="一只茶杯"), card("video", prompt="推镜头")
        self.save([image, video], [link(image, video)])
        request, disabled = self.preview(image, real=True)
        self.assertTrue(disabled["errors"])
        self.assertFalse(disabled["confirmation"])
        self.dispatch(request, disabled, 422)
        self.dispatch(*self.preview(image))
        fake = self.wait()["assets"][0]
        self.save([image, video], [link(image, video, fake)])
        self.preview(video, real=True, status=422)
        self.dispatch(*self.preview(video))
        self.assertEqual(len(self.wait()["assets"]), 2)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "local video tools not installed")
    def test_code_motion_has_no_script_or_paid_execution_and_requires_frames(self):
        source = card("text", prompt="主标题")
        motion = card("video", tool="motion.title", params={"subtitle": "副标题", "theme": "极光波纹"})
        self.save([{**motion, "params": {"script": "example"}}], [], 422)
        self.save([motion], [])
        self.preview(motion, status=422)
        self.save([source, motion], [link(source, motion)])
        self.preview(motion, real=True, status=422)
        request, preview = self.preview(motion)
        self.assertEqual(preview["prompt"], "主标题")
        self.assertEqual(preview["resolution"], "1280×720")
        self.assertEqual(preview["fps"], 24)
        self.dispatch(request, preview, status=422)
        import json
        result = self.client.post(self.path + "/frames/run", data={"request": json.dumps(request)},
                                  files=[("frame", ("a.jpg", PNG, "image/jpeg"))] * 120,
                                  headers={"X-Studio-Confirm": preview["confirmation"]})
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(self.client.get(self.path + "/history").json(), {"runs": [], "assets": []})
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])

    def test_cut_draft_uses_versions_confirm_then_replace_only_one_occurrence(self):
        a, b = card("video"), card("video")
        info = SimpleNamespace(width=1280, height=720, duration=6, has_audio=True)
        with patch("services.project_media.inspect_clip", return_value=info):
            first = self.upload(a, "a.mp4", b"clip A")
            second = self.upload(b, "b.mp4", b"clip B")
        cuts = [dict(id=uuid4().hex, asset_id=x["id"], duration=2, offset=i * .25)
                for i, x in enumerate((second, first, second))]
        self.save([a, b], [], 422, cuts=[{**cuts[0], "duration": 10}])
        self.save([a, b], [], cuts=cuts)
        self.save([a], [], cuts=cuts)
        params = dict(revision=self.rev["revision"], project_revision=0, ratio="16:9")
        preview = self.path + "/edit/preview"
        apply = self.path + "/edit/apply"
        with patch("services.studio_choices.inspect_clip", return_value=info):
            draft = self.client.post(preview, json=params)
            self.assertEqual(draft.status_code, 200, draft.text)
            token = {"X-Studio-Confirm": draft.json()["confirmation"]}
            self.assertEqual(draft.json()["draft"]["duration"], 6)
            self.assertFalse(self.studio.store.get(self.project).get("asset_clips"))
            self.assertEqual(self.client.post(apply, json=params).status_code, 422)
            self.assertEqual(self.client.post(preview, json={**params, "ratio": "9:16"}).status_code, 422)
            self.save([a], [], cuts=[cuts[0]])
            self.assertEqual(self.client.post(apply, json=params, headers=token).status_code, 409)
            self.save([a], [], cuts=cuts)
            params["revision"] = self.rev["revision"]
            token["X-Studio-Confirm"] = self.client.post(preview, json=params).json()["confirmation"]
            done = self.client.post(apply, json=params, headers=token)
            self.assertEqual(done.status_code, 200, done.text)
            self.assertEqual(self.client.post(apply, json=params, headers=token).status_code, 409)
            state = self.studio.store.get(self.project)
            self.assertEqual(len(state["asset_clips"]), 2)
            prior = state["outputs"]["video_generation"]
            self.assertEqual([r["sha256"] for r in prior], [second["sha256"],first["sha256"],second["sha256"]])
            self.assertNotEqual(prior[0]["version_id"], prior[2]["version_id"])
            self.assertEqual([c["clip_in"] for c in state["edit_decision"]["cuts"]], [0, .25, .5])
            params.update(project_revision=state["revision"])
            self.assertEqual(self.client.post(preview, json=params).status_code, 422)
            params.update(scene_index=1, cut_id=cuts[1]["id"])
            change = self.client.post(preview, json=params)
            self.assertEqual(change.status_code, 200, change.text)
            self.assertEqual(change.json()["related"], [3])
            self.assertEqual(change.json()["proposal"]["edit_changes"][0]["position"], 1)
            token["X-Studio-Confirm"] = change.json()["confirmation"]
            wrong = self.client.post(apply, json={**params, "scene_index": 3}, headers=token)
            self.assertEqual(wrong.status_code, 422)
            saved = self.client.post(apply, json=params, headers=token)
            self.assertEqual(saved.status_code, 200, saved.text)
            final = self.studio.store.get(self.project)
            adopted = final["outputs"]["video_generation"]
            self.assertEqual(adopted[1:], prior[1:])
            self.assertEqual(adopted[0]["sha256"], first["sha256"])
            self.assertEqual(final["edit_decision"]["cuts"][0]["version_id"], adopted[0]["version_id"])
            self.assertEqual(final["video_versions"][0]["version_id"], prior[0]["version_id"])
            self.assertFalse(self.studio.runtime.report(self.project)["operations"])
            archive = self.client.get(self.base + "/bundle?revision=2")
            result = self.client.post("/studio/projects/import", files={"file": ("both.zip",archive.content)})
            self.assertEqual(result.status_code, 200, result.text)
            restored = "/studio/projects/" + result.json()["id"] + "/canvas"
            self.assertEqual(self.client.get(restored).json()["document"]["cuts"], cuts)

    def test_plain_photo_and_horizontal_video_in_portrait_project_roundtrip(self):
        photo, video = card("image"), card("video")
        img = self.upload(photo)
        with patch("services.project_media.inspect_clip",
                   return_value=SimpleNamespace(width=1280, height=720, duration=5.2, has_audio=False)):
            clip = self.upload(video, "wide.mp4", b"example-clip")
        self.save([photo, video], [link(photo, video, img)])
        self.assertEqual(self.client.get(self.path + "/media/" + img["id"]).content, PNG)
        self.assertEqual(self.client.get(self.path + "/media/" + clip["id"]).content, b"example-clip")
        self.assertEqual(self.client.get(self.base).json()["assets"], [])
        archive = self.client.get(self.base + "/bundle?revision=0")
        self.assertEqual(archive.status_code, 200, archive.text if archive.status_code != 200 else "")
        restored = self.client.post("/studio/projects/import", files={"file": ("canvas.zip", io.BytesIO(archive.content))})
        self.assertEqual(restored.status_code, 200, restored.text)
        p = "/studio/projects/" + restored.json()["id"] + "/canvas"
        self.assertEqual(self.client.get(p).json()["document"], self.client.get(self.path).json()["document"])
        self.assertEqual(self.client.get(p + "/media/" + clip["id"]).content, b"example-clip")
        self.assertEqual(self.client.get(p).json()["runs"], [])

    def test_inflight_delete_retains_result_without_recreating_card(self):
        from services.canvas_generation import generate
        waiting, release = Event(), Event()

        def slow(*args):
            waiting.set()
            release.wait(3)
            return generate(*args)

        image = card("image", prompt="山")
        self.save([image], [])
        with patch("harness.canvas.generate", side_effect=slow):
            self.dispatch(*self.preview(image))
            self.assertTrue(waiting.wait(2))
            self.dispatch(*self.preview(image), 409)
            self.save([], [])
            release.set()
            self.assertEqual(self.wait()["assets"][0]["node_id"], image["id"])
        self.assertEqual(self.client.get(self.path).json()["document"]["nodes"], [])

    def test_signed_real_image_uses_ledger_without_calling_a_provider(self):
        from services.studio_runtime import current_operation
        from services.studio_assets import save_image
        from services.canvas_generation import result_asset

        def fixture(root, project, order):
            op = current_operation()
            op.before_send("image", 1)
            key = save_image(root, project, PNG)["key"]
            uri = "studio-reference://" + key
            op.saved(uri)
            return result_asset(order, uri, {})

        image = card("image", prompt="茶叶")
        self.save([image], [])
        with patch("services.canvas_generation.media_capabilities", return_value={"images": 1, "videos": 1}), \
                patch("harness.canvas.generate", side_effect=fixture) as generation:
            request, preview = self.preview(image, real=True)
            self.assertFalse(preview["errors"])
            self.dispatch(request, {"confirmation": "invalid"}, 422)
            self.dispatch(request, preview)
            self.assertEqual(self.wait()["assets"][0]["origin"], "generated")
            self.dispatch(request, preview)
            generation.assert_called_once()
            self.assertEqual(self.studio.runtime.report(self.project)["operations"][0]["status"], "done")
