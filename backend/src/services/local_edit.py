"""Compose previously uploaded local clips. This module never requests media generation."""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

_VIDEO = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska"}
_AUDIO = {".m4a": "mov", ".mp3": "mp3", ".wav": "wav", ".aac": "aac", ".flac": "flac", ".ogg": "ogg"}


def _run(command: list[str], timeout: int) -> str:
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
            encoding="utf-8", errors="replace", check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"找不到 {command[0]}，请安装 FFmpeg 并将其加入 PATH。") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{command[0]} 处理超时。") from exc
    if result.returncode:
        # Avoid returning local paths or untrusted media metadata to API clients.
        if command[0] == "ffprobe":
            raise ValueError("无法读取输入文件，请检查媒体格式及文件完整性。")
        raise RuntimeError("FFmpeg 合成失败，请检查视频解码和 H.264、AAC 编码支持。")
    return result.stdout


def _input(path: Path, *, audio: bool = False) -> list[str]:
    """Force a non-playlist demuxer even if uploaded content has a misleading suffix."""
    demuxer = (_AUDIO if audio else _VIDEO).get(path.suffix.lower())
    if not demuxer or not path.is_file():
        raise ValueError("输入文件不存在或格式不受支持。")
    options = ["-protocol_whitelist", "file", "-f", demuxer]
    if demuxer == "mov":
        options.extend(["-enable_drefs", "0", "-use_absolute_path", "0"])
    return [*options, "-i", str(path.resolve())]


@dataclass(frozen=True)
class _Clip:
    width: int
    height: int
    duration: float
    video_index: int
    has_audio: bool


def inspect_clip(path: Path) -> _Clip:
    raw = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=index,codec_type,width,height,duration:"
        "stream_disposition=attached_pic:stream_side_data=rotation",
        "-of", "json", *_input(path),
    ], timeout=30)
    try:
        data = json.loads(raw)
        streams = data["streams"]
        video = next(s for s in streams if s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic"))
        width, height = int(video["width"]), int(video["height"])
        if any(int(item.get("rotation", 0)) % 180 == 90 for item in video.get("side_data_list", [])):
            width, height = height, width
        duration = video.get("duration")
        if duration in (None, "N/A"):
            duration = data["format"]["duration"]
        seconds = float(duration)
        if not math.isfinite(seconds) or seconds <= 0 or min(width, height) < 2:
            raise ValueError
        return _Clip(width, height, seconds, int(video["index"]), any(s["codec_type"] == "audio" for s in streams))
    except (StopIteration, ValueError, TypeError, KeyError) as exc:
        raise ValueError("需要包含有效画面和时长的视频片段。") from exc


def inspect_music(path: Path) -> float:
    """Check the actual audio stream and allow album artwork, but not video tracks."""
    raw = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,duration,sample_rate,channels:stream_disposition=attached_pic",
        "-of", "json", *_input(path, audio=True),
    ], timeout=30)
    try:
        data = json.loads(raw)
        streams = data["streams"]
        if any(s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams):
            raise ValueError
        track = next(s for s in streams if s["codec_type"] == "audio")
        duration = track.get("duration")
        seconds = float(data["format"]["duration"] if duration in (None, "N/A") else duration)
        if not math.isfinite(seconds) or seconds <= 0 or min(int(track["sample_rate"]), int(track["channels"])) < 1:
            raise ValueError
        return seconds
    except (StopIteration, ValueError, TypeError, KeyError) as exc:
        raise ValueError("请选择包含有效音轨且不含视频画面的背景音乐。") from exc


def _timestamp(ms: int) -> str:
    seconds, fraction = divmod(ms, 1000)
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{second:02},{fraction:03}"


def subtitle_file(cues: list[dict], duration: float) -> str:
    lines = []
    for i, cue in enumerate(cues, 1):
        try:
            start = round(float(cue["start"]) * 1000)
            end = round(float(cue["end"]) * 1000)
            text = "\n".join(line.strip() for line in cue["text"].splitlines() if line.strip())
        except (KeyError, AttributeError, ValueError, OverflowError, TypeError) as exc:
            raise ValueError(f"第 {i} 条字幕需要起止秒数和文本。") from exc
        if not text or not 0 <= start < end <= round(duration * 1000):
            raise ValueError(f"第 {i} 条字幕为空或时间超出视频范围。")
        lines.extend([str(i), f"{_timestamp(start)} --> {_timestamp(end)}", text, ""])
    return "\n".join(lines) + "\n"


def export_size(ratio: str, resolution: str = "auto") -> tuple[int, int]:
    if resolution == "auto":
        resolution = "1080p" if ratio == "1:1" else "720p"
    sizes = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080), "4k": (3840, 2160)}
    if resolution not in sizes or ratio not in ("16:9", "9:16", "1:1"):
        raise ValueError("不支持的导出画幅或清晰度")
    w, h = sizes[resolution]
    return {"16:9": (w, h), "9:16": (h, w), "1:1": (h, h)}[ratio]


def _filters(info: list[_Clip], width: int, height: int, replace_audio: bool, silent: bool, loop_audio: bool,
             enhance: bool = False) -> str:
    filters = []
    inputs = []
    audio_format = "aformat=sample_rates=48000:channel_layouts=stereo:sample_fmts=fltp"
    for i, clip in enumerate(info):
        upscale = enhance and min(width / clip.width, height / clip.height) > 1
        scaler = ":flags=lanczos" if upscale else ""
        sharpen = "unsharp=5:5:0.35:5:5:0," if upscale else ""
        filters.append(
            f"[{i}:{clip.video_index}]setpts=PTS-STARTPTS,fps=30,"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2{scaler},{sharpen}"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]"
        )
        inputs.append(f"[v{i}]")
        if not replace_audio and not silent:
            source = f"[{i}:a:0]asetpts=PTS-STARTPTS" if clip.has_audio else "anullsrc=r=48000:cl=stereo"
            filters.append(f"{source},{audio_format},apad,atrim=duration={clip.duration:.6f},asetpts=N/SR/TB[a{i}]")
            inputs.append(f"[a{i}]")
    concat = f"{''.join(inputs)}concat=n={len(info)}:v=1"
    if replace_audio or silent:
        filters.append(f"{concat}:a=0[outv]")
        if replace_audio:
            # Count samples across loops. A non-looping narration keeps its original timing.
            timing = "N/SR/TB" if loop_audio else "PTS-STARTPTS"
            filters.append(f"[{len(info)}:a:0]asetpts={timing},{audio_format},apad[outa]")
    else:
        filters.append(f"{concat}:a=1[outv][outa]")
    return ";\n".join(filters)


def render_local(
    clips: list[Path], target: Path, *, subtitles: list[dict] | None = None, audio: Path | None = None,
    cuts: list[tuple[float, float]] | None = None, ratio: str | None = None,
    loop_audio: bool = False, silent: bool = False, resolution: str = "auto", enhance: bool = False,
) -> dict:
    """Render MP4 with original, external or no audio and an optional UTF-8 sidecar SRT."""
    if (loop_audio and audio is None) or (silent and audio is not None):
        raise ValueError("循环播放需要外部音轨，静音时不能指定音轨。")
    if not 1 <= len(clips) <= 60:
        raise ValueError("请提供 1 至 60 个视频片段。")
    if target.suffix.lower() != ".mp4" or target.resolve() in {p.resolve() for p in clips}:
        raise ValueError("请使用独立的 MP4 输出文件。")
    info = [inspect_clip(clip) for clip in clips]
    if cuts is not None:
        if len(cuts) != len(clips):
            raise ValueError("剪辑区间与素材数量不符")
        for i, (start, seconds) in enumerate(cuts):
            if not (0 <= start < start + seconds <= info[i].duration + .04):
                raise ValueError(f"第 {i+1} 镜的剪辑区间超出素材长度")
            info[i] = replace(info[i], duration=seconds)
    duration = sum(clip.duration for clip in info)
    if duration > 1800:
        raise ValueError("合成时长不能超过 1800 秒。")
    srt = subtitle_file(subtitles, duration) if subtitles else None
    subtitle_path = target.with_suffix(".srt") if srt else None
    width, height = info[0].width // 2 * 2, info[0].height // 2 * 2
    if ratio:
        width, height = export_size(ratio, resolution)
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror"]
    for i, clip in enumerate(clips):
        if cuts is not None:
            command.extend(["-ss", f"{cuts[i][0]:.6f}", "-t", f"{cuts[i][1]:.6f}"])
        command.extend(["-threads", "1", *_input(clip)])
    if audio is not None:
        if loop_audio:
            command.extend(["-stream_loop", "-1"])
        command.extend(_input(audio, audio=True))
    graph = _filters(info, width, height, audio is not None, silent, loop_audio, enhance)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        rendered = Path(tmp) / "render.mp4"
        # A large batch can exceed Windows' 32 KiB command line limit.
        if len(subprocess.list2cmdline(command)) + len(graph) > 30000:
            script = Path(tmp) / "edit.txt"
            script.write_text(graph, encoding="utf-8")
            command.extend(["-/filter_complex", str(script)])
        else:
            command.extend(["-filter_complex", graph])
        command.extend(["-map", "[outv]"])
        command.extend(["-an"] if silent else ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"])
        command.extend([
            "-map_metadata", "-1", "-map_chapters", "-1",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-movflags", "+faststart", "-shortest", "-t", f"{duration:.6f}", str(rendered),
        ])
        _run(command, timeout=1800)
        try:
            final = inspect_clip(rendered)
        except ValueError as exc:
            raise RuntimeError("无法验证合成结果。") from exc
        if ((final.width, final.height) != (width, height) or final.has_audio != (not silent)
                or abs(final.duration-duration) > max(.25, len(info)/30)):
            raise RuntimeError("输出媒体的分辨率、时长或音轨异常。")
        if subtitle_path and srt:
            sidecar = rendered.with_suffix(".srt")
            sidecar.write_text(srt, encoding="utf-8", newline="\n")
            sidecar.replace(subtitle_path)
        rendered.replace(target)
    return {
        "video_path": str(target), "subtitle_path": str(subtitle_path) if subtitle_path else None,
        "duration_seconds": final.duration, "width": width, "height": height, "clip_count": len(clips),
    }
