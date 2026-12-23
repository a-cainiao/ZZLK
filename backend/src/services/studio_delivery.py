"""Independent checks against the saved timeline and the approved export."""
from __future__ import annotations

import hashlib
import json
import math
import re

from zipfile import ZIP64_LIMIT, ZIP_STORED, ZipFile

from services.local_edit import export_size, subtitle_file
from services.project_media import EXPORT_AUDIO_LABELS, media_path
from services.studio_bundle import copy_checked
from services.studio_edit import timeline_issue
from services.studio_runtime import Conflict, fingerprint


def captions(tracks):
    return [{key: row[key] for key in ("start", "end", "text")} for row in tracks if row["text"].strip()]


def _spec_issue(settings, delivery, plan):
    resolution = delivery.get("resolution")
    enhanced = delivery.get("enhanced")
    if (delivery.get("format") != "MP4" or type(enhanced) is not bool
            or resolution not in ("auto", "480p", "720p", "1080p", "4k")):
        return "成片缺少有效的输出规格"
    width, height = export_size(settings["ratio"], resolution)
    if delivery.get("size") != f"{width}×{height}":
        return "成片尺寸与导出规格不符"
    mix = delivery.get("mix")
    mode = delivery.get("export_mode")
    # Snapshots from earlier versions have only the display label. A narration
    # project may have explicitly chosen to keep the original audio for this cut.
    if "export_mode" not in delivery and plan is None:
        mode = ("narration" if mix["narration"] else "source") if mix else next(
            (k for k, label in EXPORT_AUDIO_LABELS.items() if label == delivery.get("audio_mode")), None)
    if plan is not None and (mode != plan["export_mode"] or resolution != plan["export_resolution"]
                             or enhanced is not plan["export_enhance"]):
        return "成片的声音、分辨率或增强规格与已确认的导出计划不一致"
    allowed = ("source", "narration") if settings["audio_mode"] == "narration" else (settings["audio_mode"],)
    if mode not in allowed or (mix and bool(mix["narration"]) != (mode == "narration")):
        return "成片声音模式与当前项目或混音不符"
    music = mode == "music" or (mix and mix["music"])
    if (delivery.get("audio_mode") != ("多轨混音" if mix else EXPORT_AUDIO_LABELS[mode])
            or (music and not settings.get("music_key"))
            or delivery.get("music_key") != (settings.get("music_key") if music else None)):
        return "成片的声音或配乐与当前版本不一致"
    return ""


def delivery_issue(state, *, manifest: bool, plan=None):
    """Reject a stale cut even if the specialist returned a plausible file and digest."""
    out = state["outputs"]
    delivery = out.get("video_integration")
    tracks = out.get("timeline")
    edit = state.get("edit_decision") or {}
    if not isinstance(delivery, dict) or delivery.get("simulated") is not manifest:
        return "合成结果与本轮交付类型不一致"
    if (not tracks or delivery.get("tracks") != tracks or delivery.get("timeline_hash") != fingerprint(tracks)):
        return "交付片段、字幕或声音与当前时间线不一致"
    if delivery.get("mix") != edit.get("mix") or delivery.get("ratio") != state["settings"]["ratio"]:
        return "交付混音或画幅与当前设置不一致"
    duration = delivery.get("duration")
    if (type(duration) not in (int, float) or not math.isfinite(duration) or
            abs(duration - tracks[-1]["end"]) > (0 if manifest else 1 / 30 + .001)):
        return "交付时长与当前时间线不一致"
    gaps = sorted({r["scene_index"] for r in tracks if r.get("source") == "missing"})
    if manifest:
        if (delivery.get("format") != "剪辑清单" or delivery.get("missing_shots") != gaps or delivery.get("video_key") or
                delivery.get("audio_mode") != state["settings"]["audio_mode"]):
            return "剪辑清单的缺片标记、文件或声音模式有误"
    else:
        if gaps or delivery.get("edit_id") != edit.get("id"):
            return "成片引用了错误的剪辑版本或仍有缺片"
        if issue := _spec_issue(state["settings"], delivery, plan):
            return issue
        if (not re.fullmatch(r"[a-f0-9]{32}\.mp4", str(delivery.get("video_key"))) or
                not re.fullmatch(r"[a-f0-9]{64}", str(delivery.get("sha256"))) or
                type(delivery.get("file_bytes")) is not int or delivery["file_bytes"] <= 0):
            return "成片缺少可核对的文件记录"
        cues = captions(tracks)
        if (delivery.get("subtitles_hash") != fingerprint(cues) or
                delivery.get("subtitle_key") != (delivery["video_key"][:-4] + ".srt" if cues else "")):
            return "成片字幕与当前剪辑时码不一致"
    return ""


def archive_issue(state):
    out = state["outputs"]
    record = out.get("asset_management")
    delivery = out["video_integration"]
    if (not isinstance(record, dict) or record.get("delivery") != delivery or
            record.get("simulated") is not delivery["simulated"]):
        return "交付清单与合成版本不一致"
    if record.get("title") != state["settings"]["user_request"]:
        return "归档的创作主题与当前项目不一致"
    if record.get("storyboard") != out.get("storyboard") or record.get("assets") != out.get("asset_binding", []):
        return "归档的分镜或素材版本不一致"
    report = record.get("acceptance")
    status = "manifest" if delivery["simulated"] else delivery.get("review", {}).get("verdict", "unchecked")
    if (not isinstance(report, dict) or report.get("status") != status or
            report.get("file_checked") is not (not delivery["simulated"] and bool(delivery.get("sha256"))) or
            any(report.get(k) != delivery.get(k) for k in ("sha256", "timeline_hash"))):
        return "归档验收记录与交付文件不一致"
    shots, tracks = report.get("shots"), delivery.get("tracks", [])
    fields = ("scene_index", "version_id", "voice_version", "visual_check", "file_status")
    if not isinstance(shots, list) or len(shots) != len(tracks):
        return "归档验收镜头数与交付片段数不一致"
    for n, (shot, track) in enumerate(zip(shots, tracks), 1):
        if not isinstance(shot, dict) or any(shot.get(k) != track.get(k) for k in fields):
            return f"归档第 {n} 段的用片、声音版本或质检记录不一致"
    return ""


def package_command(message):
    return bool(re.fullmatch(r"(?:请帮我|请|帮我)?(?:核对|检查|查看|准备|打包|下载|导出)?(?:一下)?"
                             r"(?:当前|本次)?(?:成片)?交付包(?:内容|状态)?[。！!？?]?", re.sub(r"\s+", "", message)))


def _movie(root, state, delivery, package):
    """Hash the bytes actually being packed. Never follow a replaced media directory."""
    path = media_path(root, state["id"], delivery["video_key"])
    size = delivery["file_bytes"]
    if (not path.is_file() or path.is_symlink() or path.stat().st_size != size or
            path.resolve() != root.resolve() / "footage" / state["id"] / path.name):
        return False
    with path.open("rb") as source:
        if package is None:
            return hashlib.file_digest(source, "sha256").hexdigest() == delivery["sha256"]
        # The emitted name and all metadata are independent of source names.
        with package.open("movie.mp4", "w", force_zip64=size * 1.05 > ZIP64_LIMIT) as target:
            actual = copy_checked(source, target, size)
        return actual["size"] == size and actual["sha256"] == delivery["sha256"]


def _subtitles(root, state, delivery, cues):
    """The only permitted reconstruction is the identical, previously exported SRT."""
    body = subtitle_file(cues, state["outputs"]["timeline"][-1]["end"]).encode("utf-8")
    digest = hashlib.sha256(body).hexdigest()
    if digest != delivery.get("subtitle_sha256"):
        raise ValueError("时间线生成的字幕与导出记录不一致，请核对字幕和剪辑版本")
    path = media_path(root, state["id"], delivery["subtitle_key"])
    try:
        verified = (path.resolve() == root.resolve() / "footage" / state["id"] / path.name
                    and path.is_file() and not path.is_symlink() and path.stat().st_size == len(body)
                    and path.read_bytes() == body)
    except (OSError, RuntimeError):
        verified = False
    return body, dict(name="subtitles.srt", size=len(body), sha256=digest,
                      source="export" if verified else "timeline")


def check(root, state, *, package=None):
    """Check the current version read-only. A review copy never implies approval."""
    out, valid = state["outputs"], state["valid"]
    record = out.get("video_integration") or {}
    checks, files = [], []
    result = dict(revision=state["revision"], verdict="unchecked", ready=False, files=files, checks=checks)

    def add(key, status, detail):
        checks.append(dict(key=key, status=status, detail=detail))

    if not record or not valid.get("video_integration") or record.get("simulated"):
        reason = ("当前只有剪辑清单，请先用实际片段导出本地 MP4" if record.get("simulated") else
                  "当前没有有效成片，请检查工程文件或预览本地导出")
        add("movie", "failed", reason)
        return result
    issue = (delivery_issue(state, manifest=False) or timeline_issue(state)
             if valid.get("timeline") else "成片缺少有效的剪辑时间线")
    if issue:
        add("timeline", "failed", issue)
        return result
    tracks = out["timeline"]
    cues = captions(tracks)
    add("timeline", "passed", f"{len(tracks)} 段 · {tracks[-1]['end']:g} 秒 · 用片、声音与字幕版本一致")
    result.update(segments=len(tracks), duration=record["duration"], size=record["size"], captions=len(cues))
    try:
        good = _movie(root, state, record, package)
    except (OSError, RuntimeError, ValueError):
        good = False
    if good:
        add("movie", "passed", "成片与导出时的文件大小和 SHA-256 一致")
        files.append(dict(name="movie.mp4", source="export", size=record["file_bytes"], sha256=record["sha256"]))
    else:
        add("movie", "failed", "成片缺失或内容变化，请在工程文件中补回原件或重新导出")
    if cues:
        try:
            body, entry = _subtitles(root, state, record, cues)
        except ValueError as exc:
            add("subtitles", "failed", str(exc))
        else:
            files.append(entry)
            if entry["source"] == "timeline":
                add("subtitles", "warning", "字幕文件缺失或变化。包内按原时间线还原，校验值与原件一致，保留磁盘现状")
            else:
                add("subtitles", "passed", f"{len(cues)} 条字幕 · 时码和内容与成片一致")
            if package:
                package.writestr("subtitles.srt", body)
    else:
        add("subtitles", "passed", "当前成片没有字幕，包内不含 SRT")
    if valid.get("asset_management"):
        issue = archive_issue(state)
        add("archive", "failed" if issue else "passed", issue or "归档用片和验收记录与当前成片一致")
    review = record.get("review") or {}
    verdict = review.get("verdict", "unchecked")
    if verdict not in ("approved", "rejected", "unchecked") or (review and any(
            review.get(key) != record.get(key) for key in ("sha256", "timeline_hash"))):
        add("review", "failed", "验收依据与当前成片不一致，请重新确认")
    elif verdict == "rejected":
        result["verdict"] = verdict
        add("review", "failed", "成片已退回，请先按意见返修")
    elif verdict == "approved":
        result["verdict"] = verdict
        add("review", "passed", "当前成片已经人工验收")
    else:
        add("review", "warning", "成片待人工验收。下载包将标为待审版")
    if not any(row["status"] == "failed" for row in checks):
        result["ready"] = True
        result["receipt"] = fingerprint([state["id"], result, record["timeline_hash"]])
    return result


def pack(root, state, destination, receipt):
    """Ship the finished media and a minimal verification record, never a project snapshot."""
    with ZipFile(destination, "w", compression=ZIP_STORED) as package:
        report = check(root, state, package=package)
        if not report["ready"]:
            raise ValueError("。".join(row["detail"] for row in report["checks"] if row["status"] == "failed"))
        if report["receipt"] != receipt:
            raise Conflict("交付文件或验收依据已变化，请重新检查成片交付包")
        data = dict(format="studio-delivery-v1", review=report["verdict"], segments=report["segments"],
                    duration_seconds=report["duration"], frame_size=report["size"], subtitles=report["captions"],
                    files=report["files"])
        package.writestr("delivery.json", json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode())
    return "approved" if report["verdict"] == "approved" else "preview"
