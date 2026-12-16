"""Speech timing tests use generated sample values, without OS voice or video engines."""
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api import local_edit
from services import offline_speech


def _fake_voice(items):
    for item in items:
        with wave.open(item["path"], "wb") as out:
            out.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            out.writeframes(b"\0\0" * 20 + b"\x01\0" * 2205 + b"\0\0" * 10)


class OfflineSpeechTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cues = [dict(start=0.5, end=1, text="你好"), dict(start=2, end=3, text="Hello")]
        self.target = self.root / "voice.wav"

    def test_audio_is_placed_at_exact_subtitle_offsets(self):
        with patch.object(offline_speech, "_speak", side_effect=_fake_voice) as speak:
            offline_speech.synthesize_narration(self.cues, self.target)
        self.assertEqual([x["language"] for x in speak.call_args.args[0]], ["zh", "en"])
        with wave.open(str(self.target)) as track:
            self.assertEqual(track.getnframes(), 22050 * 3)
            self.assertFalse(any(track.readframes(11025)))
            self.assertEqual(track.readframes(2205), b"\x01\0" * 2205)
            self.assertFalse(any(track.readframes(22050 * 2 - track.tell())))
            self.assertEqual(track.readframes(2205), b"\x01\0" * 2205)

    def test_too_long_cue_is_rejected_without_cutting_words(self):
        self.cues[0]["end"] = 0.51
        with patch.object(offline_speech, "_speak", side_effect=_fake_voice), self.assertRaisesRegex(ValueError, "第 1 条"):
            offline_speech.synthesize_narration(self.cues, self.target)
        self.assertFalse(self.target.exists())

    def test_renderer_gets_pcm_and_audio_conflicts_fail(self):
        def render(clips, target, *, subtitles, audio):
            with wave.open(str(audio)) as track:
                self.assertEqual(track.getnframes(), 22050 * 3)
            target.write_bytes(b"placeholder")
            return dict(subtitle_path=None, duration_seconds=3.0, width=320, height=200, clip_count=1)

        self.enterContext(patch.object(local_edit, "_ROOT", self.root))
        self.enterContext(patch.object(local_edit, "Timer"))
        self.enterContext(patch.object(local_edit, "render_local", side_effect=render))
        self.enterContext(patch.object(offline_speech, "_speak", side_effect=_fake_voice))
        app = FastAPI()
        app.include_router(local_edit.router)
        client = self.enterContext(TestClient(app))
        data = dict(offline_voice="true", subtitles=json.dumps(self.cues))
        files = {"clips": ("a.mp4", b"test")}
        response = client.post("/studio/local-edit", data=data, files=files)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(list(self.root.glob("**/*.wav")))
        response = client.post("/studio/local-edit", data=data, files={**files, "audio": ("a.wav", b"track")})
        self.assertEqual(response.status_code, 422)

    def test_engine_unavailable_prompts_manual_upload(self):
        with patch("services.offline_speech.subprocess.run", side_effect=FileNotFoundError), self.assertRaisesRegex(
            offline_speech.SpeechUnavailable, "手动上传"
        ):
            offline_speech.synthesize_narration(self.cues, self.target)
