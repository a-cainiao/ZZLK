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


def extract_frame(path: Path, seconds: float) -> bytes:
    """Render one still using the same restricted inputs as the local editor."""
    info = inspect_clip(path)
    if not 0 <= seconds < info.duration:
        raise ValueError("截图时间超出原片范围")
    with TemporaryDirectory() as folder:
        target = Path(folder) / "still.jpg"
        _run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(seconds), *_input(path),
              "-map", f"0:{info.video_index}", "-frames:v", "1", "-map_metadata", "-1",
              "-q:v", "2", "-an", str(target)], timeout=45)
        if not target.is_file():
            raise ValueError("该时刻没有可解码的画面，请稍微提前截图")
        return target.read_bytes()


def trim_clip(path: Path, target: Path, start: float, length: float) -> None:
    """Always write a new clip. Keep the original audio only when one is present."""
    info = inspect_clip(path)
    if start < 0 or length <= 0 or start + length > info.duration + .001:
        raise ValueError("截取范围超出原片")
    _run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start), *_input(path), "-t", str(length),
          "-map", f"0:{info.video_index}", "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
          "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "3",
          "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-movflags", "+faststart", str(target)], timeout=240)


def transform_picture(path: Path, *, turn: str = "", aspect: str = "", anchor: str = "") -> bytes:
    """Translate enumerated editing choices to a fixed FFmpeg filter."""
    if turn:
        effect = {"顺时针 90°": "transpose=clock", "逆时针 90°": "transpose=cclock",
                  "旋转 180°": "hflip,vflip", "水平翻转": "hflip", "竖直翻转": "vflip"}[turn]
    else:
        w, h = map(int, aspect.split(":"))
        x = {"靠左": 0, "靠右": 1}.get(anchor, .5)
        y = {"靠上": 0, "靠下": 1}.get(anchor, .5)
        effect = (f"crop=w='max(1,trunc(min(iw,ih*{w}/{h})))':h='max(1,trunc(min(ih,iw*{h}/{w})))'"
                  f":x='(iw-ow)*{x}':y='(ih-oh)*{y}':exact=1")
    codec = {".jpg": "mjpeg", ".webp": "webp", ".png": "png"}[path.suffix]
    with TemporaryDirectory() as folder:
        target = Path(folder) / "picture.png"
        _run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-max_pixels", "36000000",
              "-f", "image2", "-pattern_type", "none", "-c:v", codec, "-i", str(path),
              "-frames:v", "1", "-map_metadata", "-1", "-vf", effect, "-threads", "2", str(target)], timeout=45)
        if not target.is_file():
            raise ValueError("图片解码失败，请更换原图")
        with target.open("rb") as stream:
            return stream.read(12 * 1024 * 1024 + 1)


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


def decode_recording(path: Path, target: Path, seconds: int) -> None:
    """Read at most one extra second so an overlong input is rejected, never clipped."""
    try:
        inspect_music(path)
    except ValueError as exc:
        raise ValueError("无法识别录音，请上传可播放且不含视频的音频文件") from exc
    _run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", *_input(path, audio=True),
          "-map", "0:a:0", "-map_metadata", "-1", "-t", str(seconds + 1), "-ac", "1",
          "-ar", "22050", "-c:a", "pcm_s16le", "-f", "s16le", str(target)], timeout=45)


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
             enhance: bool = False, edits: list[dict] | None = None) -> str:
    filters = []
    pictures, sound = [], []
    audio_format = "aformat=sample_rates=48000:channel_layouts=stereo:sample_fmts=fltp"
    elapsed, frame, sample = 0., 0, 0
    for i, clip in enumerate(info):
        edit = edits[i] if edits else {}
        # Round absolute boundaries. Rounding the duration of every cut in
        # isolation can put the final shot many frames behind its subtitle.
        elapsed = round(elapsed + clip.duration, 6)
        frame_end = math.ceil(elapsed * 30 - 1e-7) if i == len(info) - 1 else round(elapsed * 30)
        sample_end = round(elapsed * 48000)
        if frame_end <= frame:
            raise ValueError(f"第 {i + 1} 段不足一个输出帧，请延长片段")
        fade = ""
        if edit.get("transition") == "fade":
            seconds = min(.35, clip.duration / 3)
            fade = f",fade=t=in:d={seconds:.6f},fade=t=out:st={clip.duration-seconds:.6f}:d={seconds:.6f}"
        upscale = enhance and min(width / clip.width, height / clip.height) > 1
        scaler = ":flags=lanczos" if upscale else ""
        sharpen = "unsharp=5:5:0.35:5:5:0," if upscale else ""
        filters.append(
            f"[{i}:{clip.video_index}]setpts=PTS-STARTPTS,fps=30,"
            f"tpad=stop_mode=clone:stop=3,trim=end_frame={frame_end - frame},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2{scaler},{sharpen}"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p{fade}[v{i}]"
        )
        pictures.append(f"[v{i}]")
        if not replace_audio and not silent:
            source = (f"[{i}:a:0]asetpts=PTS-STARTPTS" if clip.has_audio and not edit.get("muted")
                      else "anullsrc=r=48000:cl=stereo")
            filters.append(f"{source},{audio_format},apad,atrim=end_sample={sample_end - sample},asetpts=N/SR/TB[a{i}]")
            sound.append(f"[a{i}]")
        frame, sample = frame_end, sample_end
    # A combined concat pads the shorter stream to the longer at every join.
    # Concatenating separately preserves both the frame and the sample clocks.
    filters.append(f"{''.join(pictures)}concat=n={len(info)}:v=1:a=0,settb=1/30,setpts=N[outv]")
    if replace_audio:
        timing = "N/SR/TB" if loop_audio else "PTS-STARTPTS"
        filters.append(f"[{len(info)}:a:0]asetpts={timing},{audio_format},apad[outa]")
    elif sound:
        filters.append(f"{''.join(sound)}concat=n={len(info)}:v=0:a=1,asetpts=N/SR/TB[outa]")
    return ";\n".join(filters)


def _mix_graph(graph: str, mix: dict, input_index: int, seconds: float) -> str:
    """Mix aligned narration and looped music into the trimmed source audio."""
    graph = graph.replace("[outa]", "[original]")
    fmt = "aformat=sample_rates=48000:channel_layouts=stereo:sample_fmts=fltp"
    lines = [graph, f"[original]volume={mix['source']/100:.3f}[src]"]
    labels = ["[src]"]
    if mix["narration"]:
        lines.append(f"[{input_index}:a:0]asetpts=N/SR/TB,{fmt},apad,atrim=duration={seconds:.6f},"
                     f"volume={mix['narration']/100:.3f}[voice]")
        input_index += 1
        labels.append("[voice]")
    if mix["music"]:
        lines.append(f"[{input_index}:a:0]asetpts=N/SR/TB,{fmt},atrim=duration={seconds:.6f},"
                     f"volume={mix['music']/100:.3f}[music]")
        if mix["duck"] and mix["narration"]:
            lines += ["[voice]asplit=2[spoken][key]",
                      "[music][key]sidechaincompress=threshold=0.025:ratio=6:attack=20:release=380[ducked]"]
            labels[-1] = "[spoken]"
            labels.append("[ducked]")
        else:
            labels.append("[music]")
    lines.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0,"
                 "alimiter=limit=0.98:level=false:latency=true[outa]")
    return ";\n".join(lines)


def render_local(
    clips: list[Path], target: Path, *, subtitles: list[dict] | None = None, audio: Path | None = None,
    cuts: list[tuple[float, float]] | None = None, ratio: str | None = None,
    loop_audio: bool = False, silent: bool = False, resolution: str = "auto", enhance: bool = False,
    mix: dict | None = None, music: Path | None = None, edits: list[dict] | None = None,
) -> dict:
    """Render MP4 with original, external or no audio and an optional UTF-8 sidecar SRT."""
    if (loop_audio and audio is None) or (silent and audio is not None):
        raise ValueError("循环播放需要外部音轨，静音时不能指定音轨。")
    if not 1 <= len(clips) <= 60:
        raise ValueError("请提供 1 至 60 个视频片段。")
    if edits is not None and len(edits) != len(clips):
        raise ValueError("剪辑决定与素材数量不符")
    if mix and (silent or loop_audio or bool(mix["narration"]) != bool(audio) or bool(mix["music"]) != bool(music)):
        raise ValueError("混音参数与输入音轨不符")
    if target.suffix.lower() != ".mp4" or target.resolve() in {p.resolve() for p in clips}:
        raise ValueError("请使用独立的 MP4 输出文件。")
    sources = {clip: inspect_clip(clip) for clip in dict.fromkeys(clips)}
    info = [sources[clip] for clip in clips]
    if cuts is not None:
        if len(cuts) != len(clips):
            raise ValueError("剪辑区间与素材数量不符")
        for i, (start, seconds) in enumerate(cuts):
            if not (0 <= start < start + seconds <= info[i].duration + .04):
                raise ValueError(f"第 {i+1} 镜的剪辑区间超出素材长度")
            info[i] = replace(info[i], duration=seconds)
    duration = round(math.fsum(clip.duration for clip in info), 6)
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
    if music is not None and mix:
        command.extend(["-stream_loop", "-1", *_input(music, audio=True)])
    graph = _filters(info, width, height, audio is not None and not mix, silent, loop_audio, enhance, edits)
    if mix:
        graph = _mix_graph(graph, mix, len(info), duration)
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
                or abs(final.duration-duration) > 1 / 30 + .001):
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
