"""Multipart upload, expiry and download tests using a fake local renderer."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api import local_edit


class LocalEditApiTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(local_edit, "_ROOT", self.root))
        self.timer = self.enterContext(patch.object(local_edit, "Timer"))
        self.renderer = self.enterContext(patch.object(local_edit, "render_local", side_effect=self._fake_render))
        app = FastAPI()
        app.include_router(local_edit.router)
        self.client = self.enterContext(TestClient(app))

    @staticmethod
    def _fake_render(clips, target, *, subtitles, audio):
        target.write_bytes(b"".join(path.read_bytes() for path in clips) + (audio.read_bytes() if audio else b""))
        sidecar = target.with_suffix(".srt") if subtitles else None
        if sidecar:
            sidecar.write_text(subtitles[0]["text"], encoding="utf-8")
        return dict(video_path=str(target), subtitle_path=str(sidecar) if sidecar else None,
                    duration_seconds=3.5, width=960, height=540, clip_count=len(clips))

    def test_upload_sorted_clips_and_download_then_expire(self):
        response = self.client.post(
            "/studio/local-edit",
            files=[
                ("clips", ("z.mp4", b"z")),
                ("clips", ("a.webm", b"a")),
                ("audio", ("s.wav", b"s")),
            ],
            data={"subtitles": json.dumps([dict(start=0, end=1, text="示例")])},
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertNotIn("video_path", result)
        self.assertEqual(result["clip_count"], 2)
        self.assertEqual(self.client.get(result["video_url"]).content, b"zas")
        self.assertEqual(self.client.get(result["subtitle_url"]).content.decode(), "示例")
        self.assertEqual({entry.suffix for entry in self.root.iterdir()}, {".mp4", ".srt"})
        self.timer.return_value.start.assert_called_once()
        os.utime(self.root / Path(result["video_url"]).name, times=(1, 1))
        self.assertEqual(self.client.get(result["video_url"]).status_code, 404)

    def test_no_audio_or_captions(self):
        response = self.client.post("/studio/local-edit", files={"clips": ("one.MOV", b"video")})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["subtitle_url"])
        self.assertEqual(self.client.get(response.json()["video_url"]).content, b"video")

    def test_reject_paths_urls_unknown_types_empty_inputs_and_overlapping_captions(self):
        for uploaded in [
            ("../unsafe.mp4", b"video"), ("http://example.invalid/a.mp4", b"url"),
            ("file.m3u8", b"playlist"), ("invalid.mp4", b""),
        ]:
            with self.subTest(name=uploaded[0]):
                response = self.client.post("/studio/local-edit", files={"clips": uploaded})
                self.assertEqual(response.status_code, 422)
        bad_cues = [dict(start=0, end=2, text="first"), dict(start=1, end=3, text="second")]
        response = self.client.post("/studio/local-edit", files={"clips": ("one.mp4", b"v")},
                                    data={"subtitles": json.dumps(bad_cues)})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get("/studio/local-edit/config.ini").status_code, 404)
        self.renderer.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))

    def test_upload_limits_and_failed_render_cleanup(self):
        files = {"clips": ("clip.mp4", b"recording")}
        with patch.object(local_edit, "_MAX_FILE", 2):
            response = self.client.post("/studio/local-edit", files=files)
        self.assertEqual(response.status_code, 413)
        self.renderer.assert_not_called()
        self.renderer.side_effect = RuntimeError("mocked rendering error")
        response = self.client.post("/studio/local-edit", files=files)
        self.assertEqual(response.status_code, 503)
        self.assertFalse(list(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()
