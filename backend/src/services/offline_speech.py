"""Render a local, subtitle-aligned mono narration track without a cloud voice service."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path


_RATE = 22050
_ENGINE_ERROR = "本机没有可用的对应语言语音引擎，或离线合成失败。可关闭自动配音并手动上传音轨。"

# This program is constant. Captions and server-generated paths are read as data from stdin.
_WINDOWS_SPEECH = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$items = [Console]::In.ReadToEnd() | ConvertFrom-Json
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(22050,
        [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    $voices = $voice.GetInstalledVoices() | Where-Object { $_.Enabled }
    foreach ($item in $items) {
        $chosen = $voices | Where-Object {
            $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $item.language
        } | Select-Object -First 1
        if (!$chosen) { throw 'Missing voice' }
        $voice.SelectVoice($chosen.VoiceInfo.Name)
        $voice.SetOutputToWaveFile($item.path, $format)
        $voice.Speak([string]$item.text)
        $voice.SetOutputToNull()
    }
} finally {
    $voice.Dispose()
}
"""


class SpeechUnavailable(RuntimeError):
    pass


class SpeechTooLong(ValueError):
    """Preserve the measured sample count for a shot-specific correction."""

    def __init__(self, index: int, required: int, capacity: int, *, shot=False):
        self.index = index
        self.required = required
        self.capacity = capacity
        self.seconds = required / _RATE
        self.available = capacity / _RATE
        label = "镜" if shot else "条"
        super().__init__(f"第 {index} {label}配音需 {self.seconds:.2f} 秒，可用 {self.available:g} 秒，"
                         "请缩短台词或延长时段。")


def _speak(items: list[dict[str, str]]) -> None:
    deadline = time.monotonic() + 120

    def run(args: list[str], data: bytes) -> None:
        try:
            subprocess.run(
                args, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                timeout=max(0.1, deadline - time.monotonic()),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SpeechUnavailable(_ENGINE_ERROR) from exc

    if os.name == "nt":
        run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SPEECH],
            json.dumps(items, ensure_ascii=True).encode("ascii"))
    else:
        for item in items:
            voice = "cmn" if item["language"] == "zh" else "en"
            run(["espeak-ng", "-b", "1", "-v", voice, "-w", item["path"], "--stdin"],
                item["text"].encode("utf-8"))


def _pcm(path: Path) -> bytes:
    try:
        with wave.open(str(path), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, _RATE):
                raise SpeechUnavailable(_ENGINE_ERROR)
            pcm = source.readframes(source.getnframes())
    except (OSError, EOFError, wave.Error) as exc:
        raise SpeechUnavailable(_ENGINE_ERROR) from exc
    # Drop only exact zeros, rounded to whole 16-bit samples.
    start = (len(pcm) - len(pcm.lstrip(b"\0"))) // 2 * 2
    end = (len(pcm.rstrip(b"\0")) + 1) // 2 * 2
    if end <= start:
        raise SpeechUnavailable(_ENGINE_ERROR)
    return pcm[start:end]


def synthesize_narration(cues: list[dict], target: Path) -> Path:
    """Accept validated, ordered subtitle cues. Leave short takes padded with silence."""
    if not cues or len(cues) > 600 or sum(len(row["text"]) for row in cues) > 12000:
        raise ValueError("自动配音需 1 至 600 条字幕，合计最多 12000 字。")
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        items = [
            {
                "language": "zh" if re.search(r"[\u3400-\u9fff]", row["text"]) else "en",
                "text": row["text"],
                "path": str(Path(directory) / f"cue-{index}.wav"),
            }
            for index, row in enumerate(cues)
        ]
        _speak(items)
        output = Path(directory) / "narration.wav"
        with wave.open(str(output), "wb") as track:
            track.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
            for index, (row, item) in enumerate(zip(cues, items), 1):
                start = round(row["start"] * _RATE)
                end = round(row["end"] * _RATE)
                if not track.tell() <= start < end <= 1800 * _RATE:
                    raise ValueError(f"第 {index} 条配音时间超出范围或与前一条重叠。")
                frames = _pcm(Path(item["path"]))
                if len(frames) // 2 > end - start:
                    raise SpeechTooLong(index, len(frames) // 2, end - start)
                track.writeframesraw(b"\0\0" * (start - track.tell()))
                track.writeframesraw(frames)
                track.writeframesraw(b"\0\0" * (end - track.tell()))
        output.replace(target)
    return target
