"""Store approved frames, existing shot clips and reversible offline exports."""
from __future__ import annotations

import hashlib
import io
import re
import wave
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from uuid import uuid4

from services.local_edit import _Clip, decode_recording, export_size, inspect_clip, inspect_music, render_local
from services.offline_speech import SpeechTooLong, synthesize_narration
from services.studio_runtime import fingerprint
from services.studio_edit import validate_mix

_SCOPED_FILE = re.compile(r"[a-f0-9]{32}\.(mp4|mov|mkv|webm|srt|wav)")
MAX_CLIP_SIZE = 256 * 1024 * 1024
MUSIC_KEY = r"[a-f0-9]{64}\.(mp3|wav|m4a)"
MAX_MUSIC_SIZE = 32 * 1024 * 1024
_MUSIC_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}
SPEECH_RATE = 22050
SELECTED_VOICES = {"recording", "audition"}
EXPORT_AUDIO_LABELS = {"source": "保留原声", "narration": "离线旁白", "music": "仅背景音乐", "silent": "静音"}
EXPORT_SLOT = BoundedSemaphore(1)
SPEECH_SLOTS = BoundedSemaphore(2)


class ClipIntegrityError(ValueError):
    """The bytes checked by step 09 are no longer available for this cut."""

    def __init__(self, issues: dict[int, str]):
        self.issues = issues
        super().__init__("。".join(f"第 {i} 镜{reason}" for i, reason in sorted(issues.items())))


def media_path(root: Path, project: str, filename: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", project) or not _SCOPED_FILE.fullmatch(filename):
        raise ValueError("找不到项目媒体")
    return root / "footage" / project / filename


@lru_cache(maxsize=256)
def _polled_digest(path, stamp):
    """Avoid rereading an unchanged file for every UI refresh or playback range."""
    return _sha(path)


def _stamp(info):
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


def media_available(root, project, filename, size=None, sha256=None):
    """Check recorded outputs by content. Explicit approval and export re-read their files."""
    if root is None:
        return True
    try:
        path = media_path(root, project, filename)
        if not path.is_file() or path.is_symlink() or path.resolve() != root.resolve() / "footage" / project / filename:
            return False
        info = path.stat()
        if info.st_size <= 0 or size is not None and size != info.st_size:
            return False
        return not sha256 or _polled_digest(path, _stamp(info)) == sha256
    except (ValueError, OSError, RuntimeError):
        return False


def clip_digest(root, project, clip, *, fresh=False):
    """Identify identical footage across uploads. Legacy takes may have no stored digest."""
    uri = clip.get("video_url", "")
    if not uri.startswith("studio-clip://"):
        return ""
    expected = clip.get("sha256") or (clip.get("review") or {}).get("sha256")
    if root is None:
        return expected or ""
    key = uri.removeprefix("studio-clip://")
    if not media_available(root, project, key, clip.get("file_bytes")):
        return ""
    path = media_path(root, project, key)
    try:
        digest = _sha(path) if fresh else _polled_digest(path, _stamp(path.stat()))
    except (OSError, ValueError, RuntimeError):
        return ""
    return digest if not expected or digest == expected else ""


def missing_speech(root, state):
    return sorted(row["scene_index"] for row in state["outputs"].get("voiceover", [])
                  if row["scene_index"] in state["valid"].get("voiceover", [])
                  and row["audio_url"].startswith("studio-speech://")
                  and not media_available(root, state["id"], row["audio_url"].removeprefix("studio-speech://"),
                                          row.get("file_bytes"), row.get("sha256") or (row.get("review") or {}).get("sha256")))


def recorded_media_available(root, state, filename):
    """A stale browser link must not silently serve a different movie or voice take."""
    out = state["outputs"]
    delivery = out.get("video_integration") or {}
    if filename == delivery.get("video_key"):
        row = delivery
    elif filename == delivery.get("subtitle_key"):
        return media_available(root, state["id"], filename, sha256=delivery.get("subtitle_sha256"))
    elif filename.endswith(".wav"):
        row = next((v for v in (*out.get("voiceover", []), *state.get("voice_versions", []))
                    if v["audio_url"] == "studio-speech://" + filename), {})
    else:
        row = next((v for v in (*out.get("video_generation", []), *state.get("video_versions", []),
                               *state.get("asset_clips", [])) if v["video_url"] == "studio-clip://" + filename), {})
        if not row:
            return True  # Generated playback copies have no source version of their own.
    return media_available(root, state["id"], filename, row.get("file_bytes"),
                           row.get("sha256") or (row.get("review") or {}).get("sha256"))


def music_path(root: Path, project: str, key: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", project) or not re.fullmatch(MUSIC_KEY, key):
        raise ValueError("无效的项目背景音乐编号")
    target = root.resolve() / "music" / project / key
    if target.resolve() != target:
        raise ValueError("无效的项目背景音乐路径")
    return target


def checked_music(root, project, key, *, polling=False):
    if not key:
        raise ValueError("等待导入背景音乐")
    try:
        path = music_path(root, project, key)
        info = path.stat()
        if not path.is_file() or not 0 < info.st_size <= MAX_MUSIC_SIZE:
            raise ValueError("背景音乐文件不可用，请重新导入")
        digest = _polled_digest(path, _stamp(info)) if polling else _sha(path)
        if digest != path.stem:
            raise ValueError("背景音乐文件已变化，请重新导入并试听")
        return path
    except (OSError, RuntimeError) as exc:
        raise ValueError("背景音乐文件已缺失或不可读，请重新导入") from exc


def music_issue(state, root, *, polling=False):
    settings = state["settings"]
    mix = (state.get("edit_decision") or {}).get("mix")
    if settings.get("audio_mode") != "music" and not (mix and mix["music"]):
        return ""
    key = settings.get("music_key")
    if not key:
        return "等待导入背景音乐"
    if root:
        try:
            checked_music(root, state["id"], key, polling=polling)
        except ValueError as exc:
            return str(exc)
    return ""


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
        # Explicit re-import can restore a damaged content-addressed copy.
        if not target.exists() or target.stat().st_size != len(data) or _sha(target) != target.stem:
            upload.replace(target)
    return dict(key=key, size=len(data), type=_MUSIC_TYPES[suffix], duration=duration)


def audition_frames(shot, limit=None):
    """Keep a full-shot audition, allowing longer cuts up to the 60 s per-shot ceiling."""
    return max(shot["duration"] * SPEECH_RATE, min(limit or 0, 60 * SPEECH_RATE))


def voice_tracks(root: Path, project: str, rows: list[dict], *, limits=None) -> None:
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
                limit = (limits or {}).get(row["scene_index"])
                frames = audition_frames(row, limit)
                cue = dict(text=row["text"], start=0, end=frames / SPEECH_RATE)
                created.append(path)
                synthesize_narration([cue], path)
                # Validate the actual output before committing this shot's checkpoint.
                pcm = audition_pcm(path, cue["end"])
                samples = voice_frames(pcm)
                if limit is not None and samples > limit:
                    raise SpeechTooLong(row["scene_index"], samples, limit, shot=True)
                if frames != row["duration"] * SPEECH_RATE:
                    row["wav_frames"] = frames
                row["audio_url"] = "studio-speech://" + path.name
                row["content_seconds"] = samples / SPEECH_RATE
                row["file_bytes"] = path.stat().st_size
                row["sha256"] = _sha(path)
        except (ValueError, RuntimeError, OSError) as exc:
            for path in created:
                path.unlink(missing_ok=True)
            if isinstance(exc, SpeechTooLong):
                raise SpeechTooLong(row["scene_index"], exc.required, exc.capacity, shot=True) from exc
            reason = "无法保存本地音轨" if isinstance(exc, OSError) else str(exc)
            raise ValueError(f"第 {row['scene_index']} 镜配音失败。{reason}") from exc


def _recording_pcm(directory, suffix, data, seconds, rate):
    # The workbench's own mono WAVs can be re-imported without FFmpeg.
    if suffix == ".wav":
        try:
            with wave.open(io.BytesIO(data)) as audio:
                if (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) == (rate, 2, 1):
                    samples = min(audio.getnframes(), (seconds + 1) * rate)
                    pcm = audio.readframes(samples)
                    if len(pcm) != samples * 2:
                        raise ValueError("录音文件不完整，请重新上传")
                    return pcm
        except (EOFError, wave.Error):
            pass  # Other encodings still have to pass the local decoder.
    source, raw = directory / ("recording" + suffix), directory / "audio.pcm"
    source.write_bytes(data)
    decode_recording(source, raw, seconds)
    return raw.read_bytes()


def import_recording(root: Path, project: str, shot: dict, name: str, data: bytes, *, limit=None) -> dict:
    """Make a local, unapproved audition without modifying the storyboard or synthesizing speech."""
    filename = Path(name.replace("\\", "/"))
    suffix = filename.suffix.lower()
    if suffix not in _MUSIC_TYPES or not data or len(data) > MAX_MUSIC_SIZE:
        raise ValueError("请上传不超过 32 MiB 的 WAV、MP3 或 M4A 录音")
    if not shot["dialogue_or_voiceover"].strip():
        raise ValueError("请先填写本镜旁白或对白，定版时会一并核对文案")
    target = media_path(root, project, uuid4().hex + ".wav")
    target.parent.mkdir(parents=True, exist_ok=True)
    duration, rate = shot["duration"], SPEECH_RATE
    frames = audition_frames(shot, limit)
    with SPEECH_SLOTS, TemporaryDirectory(dir=target.parent) as temp:
        output = Path(temp) / "take.wav"
        pcm = _recording_pcm(Path(temp), suffix, data, (frames + rate - 1) // rate, rate)
        if not pcm.strip(b"\0"):
            raise ValueError("录音没有可听内容，请检查音频文件")
        if len(pcm) > 2 * frames:
            raise ValueError(f"录音超过第 {shot['scene_index']} 镜的 {round(frames / rate, 3):g} 秒，请先裁短录音。未自动截断")
        with wave.open(str(output), "wb") as track:
            track.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            track.writeframes(pcm.ljust(2 * frames, b"\0"))
        output.replace(target)
    return dict(scene_index=shot["scene_index"], version_id=uuid4().hex, source="recording",
                **({"wav_frames": frames} if frames != duration * rate else {}),
                recording_name=filename.name[:140], recording_duration=round(len(pcm) / (2 * rate), 3),
                text=shot["dialogue_or_voiceover"], duration=duration, audio_mode="narration",
                audio_url="studio-speech://" + target.name, file_bytes=target.stat().st_size, sha256=_sha(target))


def matches_ratio(width: int, height: int, ratio: str) -> bool:
    w, h = map(int, ratio.split(":"))
    return abs(width / height / (w / h) - 1) <= .03


def import_clip(root: Path, project: str, file, name: str, duration: int | None, offset: float,
                *, required_ratio: str | None = None, validate: Callable[[Path, _Clip], None] | None = None) -> dict:
    """Store an existing shot or, without a shot duration, an entire library candidate."""
    suffix = Path(name).suffix.lower()
    if suffix not in {".mp4", ".mov", ".mkv", ".webm"}:
        raise ValueError("支持 MP4、MOV、MKV 或 WebM 视频")
    target = media_path(root, project, uuid4().hex + suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as directory:
        clip = Path(directory) / ("upload" + suffix)
        digest = hashlib.sha256()
        with clip.open("wb") as out:
            while chunk := file.read(1024 * 1024):
                if out.tell() + len(chunk) > MAX_CLIP_SIZE:
                    raise ValueError("单段视频上限为 256 MiB")
                digest.update(chunk)
                out.write(chunk)
        info = inspect_clip(clip)
        if required_ratio and not matches_ratio(info.width, info.height, required_ratio):
            raise ValueError(f"短片画幅与项目 {required_ratio} 不符。需要补边时，请直接导入指定镜头")
        if duration is None:
            duration = info.duration
        if offset < 0 or offset + duration > info.duration + .04:
            raise ValueError(f"原片 {info.duration:.2f} 秒，从所选起点无法截取 {duration} 秒")
        if info.width * info.height > 3840 * 2160 or info.duration > 1800:
            raise ValueError("支持时长不超过 30 分钟、最高 4K 的素材")
        if validate is not None:
            # Provider-specific checks run on staged bytes so a rejected receipt leaves no original.
            validate(clip, info)
        clip.replace(target)
    return dict(video_url="studio-clip://" + target.name, duration=duration, clip_in=offset,
                source_duration=info.duration, size=f"{info.width}×{info.height}", has_audio=info.has_audio,
                source="local", sha256=digest.hexdigest(), description=Path(name.replace("\\", "/")).name[:140])


def playback_copy(root: Path, state: dict, key: str) -> str:
    """Local, cached H.264 playback copy for browsers that cannot decode the source."""
    project = state["id"]
    clips = [*state["outputs"].get("video_generation", []), *state.get("video_versions", []),
             *state.get("asset_clips", [])]
    source = media_path(root, project, key)
    if not source.is_file() or not any(c.get("video_url") == "studio-clip://" + key for c in clips):
        raise ValueError("请选择当前项目已保存的原片")
    if not recorded_media_available(root, state, key):
        raise ValueError("原片文件已变化，请先检查工程文件")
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


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def audition_pcm(path: Path, duration: float) -> bytes:
    """Read a bounded mono take, including any silence added for the storyboard."""
    if not path.is_file() or path.is_symlink():
        raise ValueError("试听文件缺失，请重新配音或导入录音")
    try:
        with wave.open(str(path), "rb") as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (SPEECH_RATE, 1, 2):
                raise ValueError("试听文件音频格式不符，请重新配音")
            frames = audio.getnframes()
            if not 0 < duration <= 60 or abs(frames / SPEECH_RATE - duration) > .02:
                raise ValueError("试听文件与镜头时长不一致，请重新配音")
            pcm = audio.readframes(frames)
            if len(pcm) != frames * 2 or not pcm.strip(b"\0"):
                raise ValueError("试听内容为空或不完整，请重新配音")
            return pcm
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("无法读取试听 WAV，请重新配音") from exc


def take_pcm(path, take):
    """The storyboard duration remains the revision identity, even for a longer edit."""
    frames = take.get("wav_frames")
    if frames is None:
        return audition_pcm(path, take["duration"])
    if type(frames) is not int or not 0 < frames <= 60 * SPEECH_RATE:
        raise ValueError("试听文件时长记录无效，请重新配音或导入录音")
    pcm = audition_pcm(path, frames / SPEECH_RATE)
    if len(pcm) != 2 * frames:
        raise ValueError("试听文件采样数与记录不符，请重新配音或导入录音")
    return pcm


def voice_frames(pcm: bytes) -> int:
    """Round the last nonzero byte up to a complete signed 16-bit sample."""
    return (len(pcm.rstrip(b"\0")) + 1) // 2


def fit_voice(pcm: bytes, frames: int, scene: int) -> bytes:
    if voice_frames(pcm) > frames:
        raise ValueError(f"第 {scene} 镜裁切后无法容纳确认的旁白，请调整时长或重新配音")
    return pcm[:2 * frames]


def voice_capacities(cuts):
    """Use the shortest occurrence of each line, on the final bed's sample grid."""
    capacities, start = {}, 0
    for cut in cuts:
        end = round(start + cut["duration"], 6)
        frames = round(end * SPEECH_RATE) - round(start * SPEECH_RATE)
        i = cut["scene_index"]
        capacities[i] = min(frames, capacities.get(i, frames))
        start = end
    return capacities


def verify_take(root, project, take, text, audio, i):
    if take.get("verdict") != "approved":
        raise ValueError(f"第 {i} 镜旁白已退回，请先确认新版试听")
    if (not audio or not audio.startswith("studio-speech://") or take.get("audio") != audio or
            take.get("text_hash") != fingerprint(text)):
        raise ValueError(f"第 {i} 镜旁白或音轨已变化，请重新确认试听")
    path = media_path(root, project, audio.removeprefix("studio-speech://"))
    if not path.is_file() or path.is_symlink() or _sha(path) != take["sha256"]:
        raise ValueError(f"第 {i} 镜确认的 WAV 缺失或已改变，请重新试听")
    return path


def _voice_bed(root, project, spoken, target):
    """Copy approved PCM unchanged. Only synthesize the unapproved lines."""
    if not any(r.get("take") for r in spoken):
        try:
            return synthesize_narration([{k: r[k] for k in ("start", "end", "text")} for r in spoken], target)
        except SpeechTooLong as exc:
            scene = spoken[exc.index - 1]["scene_index"]
            raise SpeechTooLong(scene, exc.required, exc.capacity, shot=True) from exc
    rate = SPEECH_RATE
    with wave.open(str(target), "wb") as bed:
        bed.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        for n, row in enumerate(spoken):
            i, take = row["scene_index"], row["take"]
            if take:
                path = verify_take(root, project, take, row["text"], row["audio"], i)
                data = take_pcm(path, take)
            else:
                path = target.with_name(f"voice-{n}.wav")
                try:
                    synthesize_narration([dict(start=0, end=row["end"] - row["start"], text=row["text"])], path)
                except SpeechTooLong as exc:
                    raise SpeechTooLong(i, exc.required, exc.capacity, shot=True) from exc
                with wave.open(str(path), "rb") as track:
                    data = track.readframes(track.getnframes())
            start, end = round(row["start"] * rate), round(row["end"] * rate)
            if start < bed.tell():
                raise ValueError(f"第 {i} 镜旁白与上一个片段重叠，请检查剪辑时码")
            bed.writeframesraw(b"\0\0" * (start - bed.tell()))
            bed.writeframesraw(fit_voice(data, end - start, i))
    return target


def export_cut(root: Path, state: dict, *, narration: bool, resolution: str = "auto", enhance: bool = False):
    settings = state["settings"]
    mode = settings.get("audio_mode")
    music = None
    decision = state.get("edit_decision") or {}
    mix = decision.get("mix")
    validate_mix(settings, mix)
    if mode == "music" or mix and mix["music"]:
        music = checked_music(root, state["id"], settings.get("music_key"))
    narration = narration and mode not in ("music", "silent")
    if mix and bool(mix["narration"]) != narration:
        raise ValueError("导出选项与混音决定不一致，请重新选择声音方式")
    tracks = state["outputs"]["timeline"]
    files = []
    cuts = []
    cues = []
    spoken = []
    issues, digests = {}, {}
    for track in tracks:
        if not track["clip"].startswith("studio-clip://"):
            raise ValueError(f"第 {track['scene_index']} 镜缺少本地片段，不能用模拟记录导出 MP4")
        clip = media_path(root, state["id"], track["clip"].removeprefix("studio-clip://"))
        i = track["scene_index"]
        if not clip.is_file() or clip.is_symlink():
            issues[i] = "原片缺失，请重新导入"
            continue
        if track.get("file_status") == "failed":
            raise ValueError(f"第 {track['scene_index']} 镜文件检查失败，请先重新导入或检查原片")
        if track.get("clip_hash"):
            try:
                if clip not in digests:
                    digests[clip] = _sha(clip)
            except OSError:
                issues[i] = "无法读取原片，请检查文件或重新导入"
                continue
            if digests[clip] != track["clip_hash"]:
                issues[i] = "原片已变化，请重新审片"
                continue
        if track.get("visual_check") == "人工退回":
            raise ValueError(f"第 {track['scene_index']} 镜已退回，请先重新审片")
        files.append(clip)
        cuts.append((track.get("clip_in", 0), track["end"] - track["start"]))
        timing = dict(start=track["start"], end=track["end"])
        if track["text"].strip():
            cues.append({**timing, "text": track["text"]})
        if track.get("narration", "").strip():
            if narration and track.get("voice_source") in SELECTED_VOICES and not track.get("voice_approval"):
                raise ValueError(f"第 {track['scene_index']} 镜的试听版本尚未定版，请先确认试听")
            spoken.append({**timing, "text": track["narration"], "scene_index": track["scene_index"],
                           "audio": track.get("audio"), "take": track.get("voice_approval")})
    if issues:
        raise ClipIntegrityError(issues)
    if narration and not spoken:
        raise ValueError("当前没有可用的旁白，请先更新配音和时间线")
    target = media_path(root, state["id"], uuid4().hex + ".mp4")
    width, height = export_size(settings["ratio"], resolution)
    with TemporaryDirectory(dir=target.parent) as tmp:
        audio = _voice_bed(root, state["id"], spoken, Path(tmp) / "voice.wav") if narration else None
        extra = {}
        if mix:
            extra.update(mix=mix, music=music)
        elif mode == "music":
            audio = music
        if decision.get("cuts"):
            extra["edits"] = decision["cuts"]
        result = render_local(files, target, subtitles=cues, audio=audio, cuts=cuts, ratio=settings["ratio"],
                              loop_audio=mode == "music", silent=mode == "silent", resolution=resolution, enhance=enhance, **extra)
    sidecar = target.with_suffix(".srt")
    export_mode = mode if mode in ("music", "silent") else "narration" if narration else "source"
    return dict(simulated=False, format="MP4", video_key=target.name, file_bytes=target.stat().st_size,
                sha256=_sha(target), timeline_hash=fingerprint(tracks), mix=mix, music_key=settings.get("music_key") if music else None,
                subtitles_hash=fingerprint(cues), edit_id=decision.get("id"),
                size=f"{width}×{height}", resolution=resolution, enhanced=enhance,
                subtitle_key=sidecar.name if cues else "", subtitle_sha256=_sha(sidecar) if cues and sidecar.is_file() else "",
                duration=result["duration_seconds"], ratio=settings["ratio"], tracks=tracks,
                export_mode=export_mode, audio_mode="多轨混音" if mix else EXPORT_AUDIO_LABELS[export_mode])
