"""Exercise the full HTTP adapter contract against a loopback service."""
import io
import json
import os
import shutil
import subprocess
import unittest
import zipfile
from unittest.mock import patch

from comfy_fixture import EXAMPLES, Fixture
from test_canvas import CanvasCase, card, link


class LocalCanvasTests(CanvasCase):
    def setUp(self):
        super().setUp()
        self.server = self.enterContext(Fixture())
        self.enterContext(patch.dict(os.environ, self.server.env()))
        self.enterContext(patch("services.canvas_generation.get_media_service",
                                side_effect=AssertionError("unexpected model fallback")))

    def test_image_disconnect_replay_and_receipt_only_recovery(self):
        image = card("image", prompt="清晨", params={"preset": "sd-text", "seed": 1234})
        self.save([image], [])
        tools = self.client.get("/studio/canvas-tools").json()
        targets = next(t["targets"] for t in tools if t["id"] == "image")
        self.assertEqual({t["id"] for t in targets}, {"sd-text", "sd-image"})
        self.assertFalse(self.server.calls)
        self.preview(image, real=True, status=422)
        request, quote = self.preview(image)
        self.assertEqual(quote["target"]["steps"], 20)
        self.assertNotIn("/prompt", self.server.calls)
        self.server.disconnected = True
        self.dispatch(request, quote)
        self.dispatch(request, quote)
        failure = self.wait("failed")
        self.assertTrue(failure["runs"][0]["recoverable"])
        self.assertEqual(len(self.server.prompts), 1)
        self.assertEqual(self.server.prompts[0]["2"]["inputs"]["text"], "清晨")
        self.assertEqual(self.server.prompts[0]["7"]["inputs"]["seed"], 1234)
        self.server.disconnected = False
        action = f"/runs/{request['request_id']}/recover/run"
        other = self.client.post("/studio/canvases").json()["id"]
        self.assertEqual(self.client.post("/studio/projects/" + other + "/canvas" + action).status_code, 404)
        self.assertEqual(self.client.post(self.path + action).status_code, 200)
        data = self.wait()
        saved = data["assets"][0]
        self.assertEqual(saved["origin"], "local")
        self.assertEqual(saved["params"]["seed"], 1234)
        self.assertFalse(data["runs"][0]["recoverable"])
        self.assertEqual(self.client.post(self.path + action).status_code, 200)
        self.assertEqual(len(self.server.prompts), 1)
        self.assertEqual(self.server.calls.count("/history/job-1"), 2)
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])
        os.environ["CANVAS_COMFY_ENABLED"] = "false"
        image["asset_id"] = saved["id"]
        self.save([image], [])
        self.preview(image, status=422)
        raw = self.client.get(self.path + "/media/" + saved["id"]).content
        self.assertTrue(raw.startswith(b"\x89PNG"))
        package = self.client.get(self.base + "/bundle?revision=0")
        with zipfile.ZipFile(io.BytesIO(package.content)) as zip_file:
            manifest = zip_file.read("studio.json")
            self.assertNotIn(b"job-1", manifest)
            self.assertNotIn(b"CheckpointLoaderSimple", manifest)
        imported = self.client.post("/studio/projects/import", files={"file": ("saved.zip", package.content)}).json()
        restored = "/studio/projects/" + imported["id"] + "/canvas"
        self.assertEqual(self.client.get(restored + "/media/" + saved["id"]).content, raw)
        self.assertEqual(self.client.get(restored).json()["runs"], [])

    def test_img2img_only_transfers_pinned_file_after_confirmation(self):
        photo = card("image")
        a = self.upload(photo)
        dst = card("image", prompt="雾气", ratio="9:16", params={"preset": "sd-image"})
        self.save([photo, dst], [])
        self.preview(dst, status=422)
        self.save([photo, dst], [link(photo, dst, a)])
        self.server.installed = False
        self.preview(dst, status=422)
        self.server.installed = True
        req, quote = self.preview(dst)
        self.assertEqual(quote["inputs"], [a["id"]])
        self.assertFalse(self.server.uploads)
        self.dispatch(req, {**quote, "confirmation": "wrong"}, 422)
        self.assertFalse(self.server.uploads)
        self.dispatch(req, quote)
        result = self.wait()["assets"][-1]
        self.assertEqual(result["size"], "432×768")
        self.assertEqual(result["inputs"], [a["id"]])
        self.assertEqual(self.server.uploads, [self.server.prompts[0]["4"]["inputs"]["image"]])

    def test_stale_unapproved_or_malformed_profile_does_not_dispatch(self):
        folder = self.studio.store.path.parent / "profiles"
        folder.mkdir()
        os.environ["CANVAS_COMFY_WORKFLOWS"] = str(folder)
        path = folder / "test.json"
        config = json.loads((EXAMPLES / "sd-text.json").read_bytes())
        path.write_text(json.dumps(config), encoding="utf8")
        image = card("image", prompt="Test", params={"preset": "sd-text"})
        self.save([image], [])
        req, quote = self.preview(image)
        config["steps"] = 21
        path.write_text(json.dumps(config), encoding="utf8")
        self.dispatch(req, quote, 422)
        config["graph"]["1"]["class_type"] = "UnknownNode"
        path.write_text(json.dumps(config), encoding="utf8")
        self.preview(image, status=422)
        self.assertEqual(self.client.get("/studio/canvas-tools").status_code, 200)
        self.assertFalse(self.server.prompts)
        self.save([{**image, "params": {"url": "not-an-option"}}], [], 422)
        self.save([{**image, "params": {"seed": -1}}], [], 422)
        self.save([{**image, "params": {"preset": "wan-i2v"}}], [])
        self.preview(image, status=422)

    def test_wrong_output_never_downloaded(self):
        self.server.invalid_output = True
        image = card("image", prompt="sun", params={"preset": "sd-text"})
        self.save([image], [])
        self.dispatch(*self.preview(image))
        self.assertFalse(self.wait("failed")["assets"])
        self.assertNotIn("/view", self.server.calls)

    def _video_order(self):
        image = card("image")
        video = card("video", params={"preset": "wan-i2v", "seed": 0}, prompt="镜头向右")
        self.save([image, video], [link(image, video, self.upload(image))])
        return self.preview(video)

    def test_rejected_video_never_publishes_a_file_even_on_receipt_recovery(self):
        self.enterContext(patch("services.canvas_generation.which", return_value="ffprobe"))
        self.server.video = b"mock video data"
        req, quote = self._video_order()
        folder = self.studio.store.path.parent / "footage" / self.project
        valid = dict(index=2, codec_type="video", width=768, height=432, duration="5.0625",
                     nb_read_frames="81", avg_frame_rate="16/1")
        action = f"/runs/{req['request_id']}/recover/run"
        for attempt, (changes, error) in enumerate([
            ({"duration": "1"}, "时长"),
            ({"width": 384, "height": 216}, "尺寸"),
            ({"audio": True}, "静音"),
            ({"avg_frame_rate": "24/1"}, "fps"),
            ({"nb_read_frames": "80"}, "帧"),
            ({"nb_read_frames": "N/A"}, "无法核对"),
            ({"avg_frame_rate": "0/0"}, "无法核对"),
        ]):
            stream = {**valid, **changes}
            streams = [stream]
            if stream.pop("audio", False):
                streams.append({"index": 1, "codec_type": "audio"})
            probe = subprocess.CompletedProcess(["ffprobe"], 0, json.dumps({"streams": streams}))
            with self.subTest(changes=changes), patch("services.local_edit.subprocess.run", return_value=probe):
                if attempt == 0:
                    self.dispatch(req, quote)
                else:
                    self.assertEqual(self.client.post(self.path + action).status_code, 200)
                history = self.wait("failed")
                self.assertIn(error, history["runs"][0]["detail"])
                self.assertTrue(history["runs"][0]["recoverable"])
                self.assertEqual([a["kind"] for a in history["assets"]], ["image"])
                self.assertEqual(list(folder.iterdir()), [])
                self.assertEqual(len(self.server.prompts), 1)

        # A fractional timestamp rounded to milliseconds is still the confirmed clip.
        valid["duration"] = "5.063"
        probe = subprocess.CompletedProcess(["ffprobe"], 0, json.dumps({"streams": [valid]}))
        with patch("services.local_edit.subprocess.run", return_value=probe) as run:
            self.assertEqual(self.client.post(self.path + action).status_code, 200)
            asset = self.wait()["assets"][-1]
        command = run.call_args.args[0]
        self.assertIn("-count_frames", command)
        self.assertEqual(command[command.index("-select_streams") + 1], "2")
        self.assertEqual(asset["id"], req["request_id"])
        self.assertEqual([p.name for p in folder.iterdir()], [asset["key"]])
        self.assertEqual(len(self.server.prompts), 1)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_first_frame_to_video_validates_real_file_and_keeps_edits_separate(self):
        movie = self.studio.store.path.parent / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=768x432:rate=16",
                        "-frames:v", "81", "-an", "-c:v", "libx264", "-preset", "ultrafast", str(movie)],
                       check=True, timeout=30)
        self.server.video = movie.read_bytes()
        req, quote = self._video_order()
        self.assertEqual(quote["target"]["frames"], 81)
        self.dispatch(req, quote)
        result = self.wait()["assets"][-1]
        self.assertEqual(result["kind"], "video")
        self.assertEqual(result["size"], "768×432")
        self.assertAlmostEqual(result["duration"], 81 / 16, delta=.01)
        self.assertEqual(self.client.get(self.path + "/media/" + result["id"]).content, self.server.video)
        self.assertEqual(self.client.get(self.path).json()["project_revision"], 0)
        self.assertFalse(self.studio.runtime.report(self.project)["operations"])
