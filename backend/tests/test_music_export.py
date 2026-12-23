"""Exercise the offline music store and MP4 audio routing with synthetic test signals."""
from __future__ import annotations

import hashlib
import math
import shutil
import subprocess
import sys
import unittest
from array import array
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from services.local_edit import inspect_clip, render_local
from services.project_media import export_cut, media_path, music_path, save_music

PROJECT = "a" * 32
OTHER = "b" * 32


class MusicStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_invalid_paths_extensions_and_sizes_rejected_before_probe(self):
        key = "c" * 64 + ".wav"
        for project, value in (("../tmp", key), (PROJECT, "../" + key), (PROJECT, key + ".mp4"), (PROJECT, "x.wav")):
            with self.assertRaises(ValueError):
                music_path(self.root, project, value)
        with patch("services.project_media.MAX_MUSIC_SIZE", 4), patch("services.project_media.inspect_music") as probe:
            for data, suffix in ((b"", ".mp3"), (b"abcde", ".wav"), (b"abc", ".mov"), (b"abc", "../.mp3")):
                with self.assertRaises(ValueError):
                    save_music(self.root, PROJECT, data, suffix)
            probe.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_absent_music_never_falls_back_to_source(self):
        settings = {"audio_mode": "music"}
        state = {"id": PROJECT, "settings": settings, "outputs": {"timeline": []}}
        with patch("services.project_media.render_local") as render:
            for key in ("", "a" * 64 + ".m4a"):
                settings["music_key"] = key
                with self.assertRaisesRegex(ValueError, "背景音乐"):
                    export_cut(self.root, state, narration=False)
            render.assert_not_called()


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args], capture_output=True,
                          timeout=30, check=True).stdout


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
class OfflineMusicExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clip = media_path(self.root, PROJECT, "d" * 32 + ".mp4")
        self.clip.parent.mkdir(parents=True)
        ffmpeg("-f", "lavfi", "-i", "color=black:size=96x64:rate=30:duration=1",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
               "-c:v", "mpeg4", "-c:a", "aac", str(self.clip))
        self.settings = dict(ratio="16:9")
        self.state = dict(id=PROJECT, settings=self.settings, outputs=dict(timeline=[
            dict(scene_index=i + 1, clip="studio-clip://" + self.clip.name, start=i, end=i + 1,
                 text="字幕", narration="不会朗读") for i in range(2)
        ]))

    def test_invalid_audio_and_renamed_video_leave_no_music_files(self):
        for data, suffix in ((b"not a valid track", ".wav"), (self.clip.read_bytes(), ".m4a")):
            with self.assertRaises(ValueError):
                save_music(self.root, PROJECT, data, suffix)
        self.assertEqual(list((self.root / "music" / PROJECT).iterdir()), [])

    def test_fractional_cuts_stay_aligned_with_captions_and_source_sound(self):
        # Twelve short cuts at 30 fps cannot each have an integral frame count.
        # Check *every* visible boundary, not just the clipped end of the MP4.
        white = self.root / "contrast.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=white:size=96x64:rate=30:duration=1",
               "-c:v", "mpeg4", str(white))
        sources = [self.clip, white] * 6
        length = .217
        cuts = [(.1, length)] * len(sources)
        cues = [dict(start=n * length, end=(n + 1) * length, text=str(n)) for n in range(len(sources))]
        for silent in (True, False):
            with self.subTest(silent=silent):
                target = self.root / f"studio-{silent}.mp4"
                render_local(sources, target, cuts=cuts, subtitles=cues, silent=silent)
                frames = ffmpeg("-i", str(target), "-map", "0:v:0", "-vf", "scale=1:1,format=gray",
                                "-f", "rawvideo", "pipe:1")
                transitions = [i for i in range(1, len(frames)) if (frames[i] > 128) != (frames[i-1] > 128)]
                self.assertEqual(len(transitions), len(sources) - 1)
                for n, frame in enumerate(transitions, 1):
                    self.assertAlmostEqual(frame / 30, n * length, delta=1 / 60 + 1e-6)
                self.assertAlmostEqual(len(frames) / 30, len(sources) * length, delta=1 / 30)
                self.assertIn("00:00:02,387 --> 00:00:02,604", target.with_suffix(".srt").read_text("utf8"))
                if not silent:
                    pcm = array("h", ffmpeg("-i", str(target), "-map", "0:a:0", "-ac", "1", "-ar", "8000",
                                           "-f", "s16le", "pipe:1"))
                    if sys.byteorder != "little":
                        pcm.byteswap()
                    # Even shots carry a tone. The alternating shots have no audio.
                    for n in range(len(cuts)):
                        center = round((n + .5) * length * 8000)
                        self.assertEqual(max(map(abs, pcm[center-160:center+160])) > 100, n % 2 == 0)

    def check_tone(self, video, expected, excluded):
        # Inspect the beginning and end, including samples beyond the first music loop.
        pcm = array("h", ffmpeg("-i", str(video), "-map", "0:a:0", "-ac", "1", "-ar", "8000",
                                "-f", "s16le", "pipe:1"))
        if sys.byteorder != "little":
            pcm.byteswap()
        self.assertAlmostEqual(len(pcm) / 8000, 2, delta=0.05)
        for start in (800, 8800, 14400):
            block = pcm[start:start + 800]

            def energy(hz):
                phase = 2 * math.pi * hz / 8000
                return abs(sum(v * complex(math.cos(phase * i), math.sin(phase * i)) for i, v in enumerate(block)))

            self.assertGreater(energy(expected), 100000)
            self.assertLess(energy(excluded), energy(expected) / 20)

    def test_short_music_loops_long_music_trims_and_source_never_mixes(self):
        for suffix, duration in ((".wav", 0.5), (".mp3", 0.5), (".m4a", 0.5), (".m4a", 3)):
            with self.subTest(suffix=suffix, duration=duration):
                music = self.root / f"tone-{duration}{suffix}"
                ffmpeg("-f", "lavfi", "-i", f"sine=frequency=880:duration={duration}", str(music))
                data = music.read_bytes()
                saved = save_music(self.root, PROJECT, data, suffix.upper())
                self.assertEqual(saved["key"], hashlib.sha256(data).hexdigest() + suffix)
                self.assertEqual(saved["size"], len(data))
                self.assertAlmostEqual(saved["duration"], duration, delta=.08)
                self.assertEqual(music_path(self.root, PROJECT, saved["key"]).read_bytes(), data)
                self.assertFalse(music_path(self.root, OTHER, saved["key"]).exists())
                self.settings.update(audio_mode="music", music_key=saved["key"])
                with patch("services.project_media.synthesize_narration") as speak:
                    result = export_cut(self.root, self.state, narration=True)
                    speak.assert_not_called()
                self.assertEqual(result["audio_mode"], "仅背景音乐")
                self.assertAlmostEqual(result["duration"], 2, delta=.04)
                self.check_tone(media_path(self.root, PROJECT, result["video_key"]), 880, 440)

    def test_silent_has_no_stream_source_unchanged_and_subtitles_preserved(self):
        self.settings.update(audio_mode="silent")
        with patch("services.project_media.synthesize_narration") as speak:
            result = export_cut(self.root, self.state, narration=True)
            speak.assert_not_called()
        self.assertEqual(result["audio_mode"], "静音")
        self.assertFalse(inspect_clip(media_path(self.root, PROJECT, result["video_key"])).has_audio)
        captions = media_path(self.root, PROJECT, result["subtitle_key"])
        self.assertEqual(captions.read_text(encoding="utf8").count("字幕"), 2)
        self.settings.pop("audio_mode")
        original = export_cut(self.root, self.state, narration=False)
        self.assertEqual(original["audio_mode"], "保留原声")
        self.check_tone(media_path(self.root, PROJECT, original["video_key"]), 440, 880)
