"""Store approved frames, existing shot clips and reversible offline exports."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from uuid import uuid4

from services.local_edit import export_size, inspect_clip, inspect_music, render_local
from services.offline_speech import synthesize_narration

_SCOPED_FILE = re.compile(r"[a-f0-9]{32}\.(mp4|mov|mkv|webm|srt|wav)")
MAX_CLIP_SIZE = 256 * 1024 * 1024
MUSIC_KEY = r"[a-f0-9]{64}\.(mp3|wav|m4a)"
MAX_MUSIC_SIZE = 32 * 1024 * 1024
_MUSIC_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}
EXPORT_SLOT = BoundedSemaphore(1)
SPEECH_SLOTS = BoundedSemaphore(2)


def media_path(root: Path, project: str, filename: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", project) or not _SCOPED_FILE.fullmatch(filename):
        raise ValueError("找不到项目媒体")
    return root / "footage" / project / filename


def music_path(root: Path, project: str, key: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", project) or not re.fullmatch(MUSIC_KEY, key):
        raise ValueError("无效的项目背景音乐编号")
    target = root.resolve() / "music" / project / key
    if target.resolve() != target:
        raise ValueError("无效的项目背景音乐路径")
    return target


def save_music(root: Path, project: str, data: bytes, suffix: str) -> dict:
    suffix = suffix.lower()
    if suffix not in _MUSIC_TYPES:
        raise ValueError("背景音乐支持 MP3、WAV 或 M4A 音频")
    if not data or len(data) > MAX_MUSIC_SIZE:
        raise ValueError("背景音乐不能为空或超过 32 MiB")
    key = hashlib.sha256(data).hexdigest() + suffix
    target = music_path(root, project, key)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        upload = Path(tmp) / ("music" + suffix)
        upload.write_bytes(data)
        try:
            duration = inspect_music(upload)
        except RuntimeError as exc:
            raise ValueError(str(exc)) from exc
        if not target.exists():
            upload.replace(target)
    return dict(key=key, size=len(data), type=_MUSIC_TYPES[suffix], duration=duration)


def voice_tracks(root: Path, project: str, rows: list[dict]) -> None:
    """Synthesize only selected takes. Failed batches never expose incomplete audio."""
    voiced = [row for row in rows if row["text"].strip()]
    if not voiced:
        raise ValueError("当前镜头没有可试听的台词或旁白")
    created = []
    with SPEECH_SLOTS:
        try:
            for row in voiced:
                path = media_path(root, project, uuid4().hex + ".wav")
                path.parent.mkdir(parents=True, exist_ok=True)
                cue = dict(text=row["text"], start=0, end=row["duration"])
                synthesize_narration([cue], path)
                created.append(path)
                row["audio_url"] = "studio-speech://" + path.name
        except (ValueError, RuntimeError, OSError) as exc:
            for path in created:
                path.unlink(missing_ok=True)
            reason = "无法保存本地音轨" if isinstance(exc, OSError) else str(exc)
            raise ValueError(f"第 {row['scene_index']} 镜配音失败。{reason}") from exc


def import_clip(root: Path, project: str, file, name: str, duration: int, offset: float) -> dict:
    suffix = Path(name).suffix.lower()
    if suffix not in {".mp4", ".mov", ".mkv", ".webm"}:
        raise ValueError("支持 MP4、MOV、MKV 或 WebM 视频")
    target = media_path(root, project, uuid4().hex + suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as directory:
        clip = Path(directory) / ("upload" + suffix)
        with clip.open("wb") as out:
            while chunk := file.read(1024 * 1024):
                if out.tell() + len(chunk) > MAX_CLIP_SIZE:
                    raise ValueError("单段视频上限为 256 MiB")
                out.write(chunk)
        info = inspect_clip(clip)
        if offset < 0 or offset + duration > info.duration + .04:
            raise ValueError(f"原片 {info.duration:.2f} 秒，从所选起点无法截取 {duration} 秒")
        if info.width * info.height > 3840 * 2160 or info.duration > 1800:
            raise ValueError("支持时长不超过 30 分钟、最高 4K 的素材")
        clip.replace(target)
    return dict(video_url="studio-clip://" + target.name, duration=duration, clip_in=offset,
                source_duration=info.duration, size=f"{info.width}×{info.height}", has_audio=info.has_audio,
                source="local", description=Path(name.replace("\\", "/")).name[:140])


def playback_copy(root: Path, state: dict, key: str) -> str:
    """Local, cached H.264 playback copy for browsers that cannot decode the source."""
    project = state["id"]
    clips = [*state["outputs"].get("video_generation", []), *state.get("video_versions", []),
             *state.get("asset_clips", [])]
    source = media_path(root, project, key)
    if not source.is_file() or not any(c.get("video_url") == "studio-clip://" + key for c in clips):
        raise ValueError("请选择当前项目已保存的原片")
    ratio = state["settings"]["ratio"]
    name = hashlib.sha256(f"playback-v1:{key}:{ratio}".encode()).hexdigest()[:32] + ".mp4"
    target = media_path(root, project, name)
    if target.is_file():
        return name
    if not EXPORT_SLOT.acquire(blocking=False):
        raise ValueError("本机正在导出其他片段，请稍后重试")
    try:
        render_local([source], target, ratio=ratio, resolution="720p", silent=not inspect_clip(source).has_audio)
    finally:
        EXPORT_SLOT.release()
    return name


def export_cut(root: Path, state: dict, *, narration: bool, resolution: str = "auto", enhance: bool = False):
    settings = state["settings"]
    mode = settings.get("audio_mode")
    music = None
    if mode == "music":
        key = settings.get("music_key")
        if not key:
            raise ValueError("请先上传背景音乐，再导出仅含音乐的成片")
        music = music_path(root, state["id"], key)
        if not music.is_file():
            raise ValueError("项目背景音乐已缺失，请重新上传")
    narration = narration and mode not in ("music", "silent")
    tracks = state["outputs"]["timeline"]
    files = []
    cuts = []
    cues = []
    spoken = []
    for track in tracks:
        if not track["clip"].startswith("studio-clip://"):
            raise ValueError(f"第 {track['scene_index']} 镜缺少本地片段，不能用模拟记录导出 MP4")
        clip = media_path(root, state["id"], track["clip"].removeprefix("studio-clip://"))
        if not clip.is_file():
            raise ValueError(f"第 {track['scene_index']} 镜的原片缺失，请重新导入")
        files.append(clip)
        cuts.append((track.get("clip_in", 0), track["end"] - track["start"]))
        timing = dict(start=track["start"], end=track["end"])
        if track["text"].strip():
            cues.append({**timing, "text": track["text"]})
        if track.get("narration", "").strip():
            spoken.append({**timing, "text": track["narration"]})
    if narration and not spoken:
        raise ValueError("当前没有可用的旁白，请先更新配音和时间线")
    target = media_path(root, state["id"], uuid4().hex + ".mp4")
    width, height = export_size(settings["ratio"], resolution)
    with TemporaryDirectory(dir=target.parent) as tmp:
        audio = synthesize_narration(spoken, Path(tmp) / "voice.wav") if narration else music
        result = render_local(files, target, subtitles=cues, audio=audio, cuts=cuts, ratio=settings["ratio"],
                              loop_audio=mode == "music", silent=mode == "silent", resolution=resolution, enhance=enhance)
    return dict(simulated=False, format="MP4", video_key=target.name,
                size=f"{width}×{height}", resolution=resolution, enhanced=enhance,
                subtitle_key=target.with_suffix(".srt").name if cues else "",
                duration=result["duration_seconds"], ratio=settings["ratio"], tracks=tracks,
                audio_mode={"music": "仅背景音乐", "silent": "静音"}.get(mode, "离线旁白" if narration else "保留原声"))
