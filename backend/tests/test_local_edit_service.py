"""Exercise FFmpeg command construction only, without running media tools."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from services.local_edit import render_local


def _mock_media_tool(args, **kwargs):
    path = Path(args[-1])
    if args[0] == "ffprobe":
        wide = path.name == "second.mkv"
        streams = [{"index": 0, "codec_type": "video", "width": 1280 if wide else 720,
                    "height": 720 if wide else 1280, "duration": "5" if path.name == "render.mp4" else "2.5"}]
        if not wide:
            streams.append({"index": 1, "codec_type": "audio"})
        return subprocess.CompletedProcess(args, 0, json.dumps({"streams": streams}))
    assert args[0] == "ffmpeg"
    path.touch()
    return subprocess.CompletedProcess(args, 0)


class LocalEditTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.clips = [root / "第一 幕.mp4", root / "second.mkv"]
        self.audio = root / "voice.wav"
        for item in [*self.clips, self.audio]:
            item.touch()
        self.target = root / "result.mp4"
        stub = patch("services.local_edit.subprocess.run", side_effect=_mock_media_tool)
        self.run_tool = stub.start()
        self.addCleanup(stub.stop)

    def test_mixed_sizes_silent_clip_and_external_subtitles(self):
        result = render_local(self.clips, self.target, subtitles=[{"start": 0.01, "end": 1.2, "text": "江边日出"}])
        self.assertEqual((result["width"], result["height"], result["duration_seconds"]), (720, 1280, 5))
        self.assertEqual(Path(result["subtitle_path"]).read_text(encoding="utf-8"),
                         "1\n00:00:00,010 --> 00:00:01,200\n江边日出\n\n")
        command = self.run_tool.call_args_list[2].args[0]
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("anullsrc", graph)
        self.assertIn("pad=720:1280", graph)
        self.assertIn("concat=n=2:v=1:a=0", graph)
        self.assertIn("concat=n=2:v=0:a=1", graph)
        self.assertEqual(command.count("-protocol_whitelist"), 2)
        self.assertEqual(command[command.index("-enable_drefs") + 1], "0")
        self.assertNotIn("江边日出", graph)

    def test_replacing_audio(self):
        result = render_local(self.clips, self.target, audio=self.audio)
        command = self.run_tool.call_args_list[2].args[0]
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("[2:a:0]", graph)
        self.assertNotIn("[0:a:0]", graph)
        self.assertIn("-shortest", command)
        self.assertIsNone(result["subtitle_path"])

    def test_refuses_bad_inputs_and_subtitle_timings(self):
        for clips in ([], [self.target], [self.audio], self.clips * 31):
            with self.assertRaises(ValueError):
                render_local(clips, self.target)
        self.run_tool.assert_not_called()
        with self.assertRaises(ValueError):
            render_local(self.clips, self.target, subtitles=[{"start": 1, "end": 6, "text": "超时"}])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.run_tool.call_count, 2)

    def test_missing_executable(self):
        self.run_tool.side_effect = FileNotFoundError
        with self.assertRaisesRegex(RuntimeError, "ffprobe"):
            render_local(self.clips, self.target)


if __name__ == "__main__":
    unittest.main()
