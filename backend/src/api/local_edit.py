"""Bounded local uploads and expiring download links for the offline editor."""
from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path
from threading import Timer
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile

from services.local_edit import render_local
from services.project_media import EXPORT_SLOT
from services.offline_speech import SpeechUnavailable, synthesize_narration
from settings import PROJECT_ROOT


router = APIRouter(prefix="/studio")
_ROOT = PROJECT_ROOT / "runtime" / "local-edits"
_VIDEO = {".mp4", ".mov", ".webm", ".mkv"}
_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
_MIB = 1024 * 1024
_MAX_TOTAL = 512 * _MIB
_MAX_FILE = 256 * _MIB
_MAX_CACHE = 4096 * _MIB
_TTL = 1800
_SLOT = EXPORT_SLOT
_OUTPUT = re.compile(r"[a-f0-9]{32}\.(mp4|srt)")


class Cue(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True, strict=True)
    start: float = Field(ge=0, lt=1800)
    end: float = Field(gt=0, le=1800)
    text: str = Field(min_length=1, max_length=1000)


def _cues(raw: str | UploadFile) -> list[dict]:
    if not isinstance(raw, str):
        raise HTTPException(422, "字幕必须是时间轴数据")
    try:
        rows = TypeAdapter(list[Cue]).validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(422, "字幕需提供起止秒数和正文") from exc
    if len(rows) > 600:
        raise HTTPException(422, "最多支持 600 条字幕")
    previous = 0.0
    for row in rows:
        if row.start < previous or row.start >= row.end or "\x00" in row.text:
            raise HTTPException(422, "字幕需按时间顺序排列，不能重叠或为空")
        previous = row.end
    return [row.model_dump() for row in rows]


def _save(upload: UploadFile | str, base: Path, extensions: set[str], remaining: int) -> Path:
    if not isinstance(upload, UploadFile) or not upload.filename or re.search(r"[/\\:\x00]", upload.filename):
        raise HTTPException(422, "请上传本地文件，不能传入路径或链接")
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in extensions:
        raise HTTPException(422, "不支持的文件格式")
    # Only the allowlisted extension is reused. The client never provides a path.
    path = base.with_suffix(suffix)
    with path.open("xb") as output:
        while chunk := upload.file.read(_MIB):
            if output.tell() + len(chunk) > min(_MAX_FILE, remaining):
                raise HTTPException(413, "单个文件最多 256 MiB，合计最多 512 MiB")
            output.write(chunk)
        if not output.tell():
            raise HTTPException(422, "不能上传空文件")
    return path


def _remove(paths: tuple[Path, ...]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Windows can keep an active download open. The next sweep tries again.
            pass


def _render(form: FormData) -> dict:
    clips, tracks = form.getlist("clips"), form.getlist("audio")
    if not 1 <= len(clips) <= 60 or len(tracks) > 1:
        raise HTTPException(422, "请上传 1 至 60 段视频和最多一条音轨")
    if set(form) - {"clips", "audio", "subtitles", "offline_voice"}:
        raise HTTPException(422, "仅支持视频、音轨、字幕和离线配音")
    subtitles = _cues(form.get("subtitles", "[]"))
    voice = form.get("offline_voice", "false")
    if voice not in ("true", "false") or (voice == "true" and (tracks or not subtitles)):
        raise HTTPException(422, "离线配音需要字幕，且不能同时上传替换音轨")
    _ROOT.mkdir(parents=True, exist_ok=True)
    # Reclaim exports after restarts as well as on the regular expiry timer.
    used = 0
    for path in _ROOT.iterdir():
        if _OUTPUT.fullmatch(path.name) and not path.is_symlink():
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if stat.st_mtime < time.time() - _TTL:
                _remove((path,))
            else:
                used += stat.st_size
    if used >= _MAX_CACHE:
        raise HTTPException(507, "导出缓存已满，请稍后重试")

    with tempfile.TemporaryDirectory(dir=_ROOT) as directory:
        work = Path(directory)
        inputs: list[Path] = []
        remaining = _MAX_TOTAL
        for i, upload in enumerate(clips):
            path = _save(upload, work / f"clip-{i}", _VIDEO, remaining)
            remaining -= path.stat().st_size
            inputs.append(path)
        audio = _save(tracks[0], work / "audio", _AUDIO, remaining) if tracks else None
        if voice == "true":
            audio = synthesize_narration(subtitles, work / "narration.wav")
        target = work / "output.mp4"
        result = render_local(inputs, target, subtitles=subtitles, audio=audio)
        export_size = target.stat().st_size
        if result["subtitle_path"]:
            export_size += target.with_suffix(".srt").stat().st_size
        if used + export_size > _MAX_CACHE:
            raise HTTPException(507, "导出缓存空间不足，请稍后重试")
        exported = _ROOT / f"{uuid4().hex}.mp4"
        sidecar = exported.with_suffix(".srt")
        files = (exported, sidecar)
        try:
            target.replace(exported)
            if result["subtitle_path"]:
                target.with_suffix(".srt").replace(sidecar)
            cleanup = Timer(_TTL, _remove, args=(files,))
            cleanup.daemon = True
            cleanup.start()
        except Exception:
            _remove(files)
            raise
    return {
        "video_url": f"/studio/local-edit/{exported.name}",
        "subtitle_url": f"/studio/local-edit/{sidecar.name}" if result["subtitle_path"] else None,
        "expires_in": _TTL,
        **{key: result[key] for key in ("duration_seconds", "width", "height", "clip_count")},
    }


@router.post("/local-edit")
async def local_edit(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "multipart/form-data":
        raise HTTPException(415, "请使用表单上传本地文件")
    size = request.headers.get("content-length", "")
    if not size.isdigit() or len(size) > 12:
        raise HTTPException(411, "请指定上传大小")
    if int(size) > _MAX_TOTAL + _MIB:
        raise HTTPException(413, "上传总大小不能超过 512 MiB")
    if not _SLOT.acquire(blocking=False):
        raise HTTPException(429, "已有合成任务，请稍后重试")
    try:
        async with request.form(max_files=61, max_fields=2, max_part_size=256 * 1024) as form:
            return await run_in_threadpool(_render, form)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except SpeechUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, "合成失败，请检查 FFmpeg、FFprobe 和媒体格式") from exc
    except OSError as exc:
        raise HTTPException(500, "无法处理临时文件，请检查磁盘空间和目录权限") from exc
    finally:
        _SLOT.release()


@router.get("/local-edit/{filename}")
def download_local_edit(filename: str):
    if not _OUTPUT.fullmatch(filename):
        raise HTTPException(404, "下载链接无效")
    path = _ROOT / filename
    if path.is_symlink() or not path.is_file() or path.stat().st_mtime < time.time() - _TTL:
        raise HTTPException(404, "成片不存在或已过期")
    return FileResponse(
        path,
        filename=f"studio{path.suffix}",
        media_type="video/mp4" if path.suffix == ".mp4" else "application/x-subrip",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
