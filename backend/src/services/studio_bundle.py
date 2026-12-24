"""Portable, non-executable snapshots of a project and its referenced media."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from pydantic import TypeAdapter

from graphs.state import KeyElement, StoryboardScene
from graphs.studio import BY_ID, Settings
from services.canvas_store import CanvasArchive
from services.project_media import MAX_MUSIC_SIZE, MUSIC_KEY, SPEECH_RATE, media_path
from services.studio_assets import AssetCard, IMAGE_KEY, MAX_IMAGE_SIZE, ShotAssets, reference_path
from services.studio_choices import SavedSelection
from services.studio_edit import EditDecision
from services.studio_runtime import fingerprint

MAX_BYTES = 2 * 1024**3
MAX_FILES = 4096
MAX_JSON = 24 * 1024**2
FORMAT = "studio-snapshot-v1"
# Explicit allowlist. Never serialize active runs, credentials, tool approvals,
# pending operations or references to history rows in a different database.
FIELDS = {"title", "settings", "origins", "outputs", "valid", "assets", "locks", "memory", "history",
          "retained_first", "artwork_candidates", "asset_clips", "artwork_guides", "video_versions",
          "selections", "voice_approvals", "voice_versions", "reviews", "edit_decision", "recovered_frames", "memory_context"}
CLIP = r"[a-f0-9]{32}\.(?:mp4|mov|mkv|webm)"
WAV = r"[a-f0-9]{32}\.wav"
LOCAL_URIS = {"studio-reference": IMAGE_KEY, "studio-clip": CLIP, "studio-speech": WAV}


def local_paths(root, project, snapshot):
    files = {}

    def collect(value):
        if isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, str):
            scheme, _, key = value.partition("://")
            if scheme in LOCAL_URIS:
                if not re.fullmatch(LOCAL_URIS[scheme], key):
                    raise ValueError("工程包含无效的媒体编号")
            else:
                key = value
            if re.fullmatch(IMAGE_KEY, key):
                files["references/" + key] = reference_path(root, project, key)
            elif re.fullmatch(MUSIC_KEY, key):
                # Collect even a broken path. Export and inspection check its
                # resolved location and can then identify the affected entry.
                files["music/" + key] = root / "music" / project / key
            elif re.fullmatch(r"[a-f0-9]{32}\.(mp4|mov|mkv|webm|srt|wav)", key):
                files["footage/" + key] = media_path(root, project, key)
    # Canvas text may legitimately contain examples of file names. Only asset keys
    # refer to project files, never prompt text or a node title.
    collect({k: v for k, v in snapshot.items() if k != "canvas"})
    for asset in snapshot.get("canvas", {}).get("assets", []):
        if asset["key"]:
            collect(asset["key"])
    return files


def copy_checked(src, dst, limit):
    size, digest = 0, hashlib.sha256()
    while data := src.read(1024 * 1024):
        size += len(data)
        if size > limit:
            raise ValueError("工程文件超出大小限制")
        digest.update(data)
        dst.write(data)
    return dict(size=size, sha256=digest.hexdigest())


@dataclass
class FileEvidence:
    """Every known reference to one file must agree before it can be used."""
    label: str = ""
    sha256: str = ""
    size: int | None = None
    conflict: bool = False

    def add(self, label, sha256=None, size=None):
        self.label = self.label or label
        if sha256:
            if not isinstance(sha256, str) or not re.fullmatch("[a-f0-9]{64}", sha256) or self.sha256 and self.sha256 != sha256:
                self.conflict = True
            else:
                self.sha256 = sha256
        if size is not None:
            if type(size) is not int or size < 1 or self.size is not None and self.size != size:
                self.conflict = True
            else:
                self.size = size

    def matches(self, info):
        return (not self.conflict and (not self.sha256 or self.sha256 == info["sha256"])
                and (self.size is None or self.size == info["size"]))


def file_evidence(snapshot, names):
    """One set of checks for the file inspector, ZIP export and project import."""
    records = {name: FileEvidence() for name in names}
    for name, record in records.items():
        if not name.startswith("footage/"):
            record.add("背景音乐" if name.startswith("music/") else "参考图", Path(name).stem)

    def footage(key, label, *items):
        record = records.get("footage/" + key)
        if not record:
            raise ValueError(label + "缺少项目媒体记录")
        for item in items:
            if item:
                record.add(label, item.get("sha256"), item.get("file_bytes"))

    out = snapshot["outputs"]
    for rows, role in ((out.get("video_generation", []), "原片"), (snapshot.get("video_versions", []), "历史原片"),
                       (snapshot.get("asset_clips", []), "候选短片")):
        for clip in rows:
            if clip["video_url"].startswith("studio-clip://"):
                label = f"第 {clip['scene_index']} 镜{role}" if clip.get("scene_index") else role
                footage(clip["video_url"].removeprefix("studio-clip://"), label, clip, clip.get("review"))
    for rows, role in ((out.get("voiceover", []), "旁白"), (snapshot.get("voice_versions", []), "历史旁白")):
        for voice in rows:
            if voice["audio_url"].startswith("studio-speech://"):
                footage(voice["audio_url"].removeprefix("studio-speech://"), f"第 {voice['scene_index']} 镜{role}",
                        voice, voice.get("review"))
    for take in snapshot.get("voice_approvals", {}).values():
        if take.get("audio"):
            footage(take["audio"].removeprefix("studio-speech://"), "定版旁白", take)
    delivery = out.get("video_integration") or {}
    if delivery.get("video_key"):
        footage(delivery["video_key"], "成片文件", delivery, delivery.get("review"))
    if delivery.get("subtitle_key"):
        footage(delivery["subtitle_key"], "成片字幕", {"sha256": delivery.get("subtitle_sha256")})
    for track in out.get("timeline", []):
        if track.get("clip_hash") and track["clip"].startswith("studio-clip://"):
            footage(track["clip"].removeprefix("studio-clip://"), f"时间线第 {track['scene_index']} 镜原片",
                    {"sha256": track["clip_hash"]})
    # A shared original keeps its Studio shot label and must match both records.
    for asset in snapshot.get("canvas", {}).get("assets", []):
        if asset["kind"] == "video" and asset["key"]:
            footage(asset["key"], "画布视频", asset)
    return records


def _verify_evidence(snapshot, index):
    """Compare streamed bytes with the project's prior checks, not only the ZIP index."""
    for name, record in file_evidence(snapshot, index).items():
        if not record.matches(index[name]):
            raise ValueError(record.label + "与项目保存的版本不一致，请检查原文件")


def snapshot_of(state, *, canvas=None):
    snapshot = json.loads(json.dumps({k: state[k] for k in FIELDS if k in state}, allow_nan=False))
    # Only accept the separate, validated canvas archive, never transient Studio state.
    if canvas is not None:
        snapshot["canvas"] = canvas
    return snapshot


def pack(root, state, destination, *, canvas=None):
    snapshot = snapshot_of(state, canvas=canvas)
    files = local_paths(root, state["id"], snapshot)
    if len(files) > MAX_FILES:
        raise ValueError("工程包含的文件过多，请精简项目")
    index = {}
    remaining = MAX_BYTES
    with ZipFile(destination, "w", compression=ZIP_STORED) as out:
        for name, path in sorted(files.items()):
            if not path.is_file() or path.resolve() != root.resolve() / name.split("/")[0] / state["id"] / path.name:
                raise ValueError(f"无法打包，项目文件已缺失 · {name}")
            with path.open("rb") as src, out.open(name, "w") as dst:
                info = copy_checked(src, dst, remaining)
            index[name] = info
            remaining -= info["size"]
        _verify_evidence(snapshot, index)
        data = dict(format=FORMAT, revision=state["revision"], project=snapshot, files=index,
                    checksum=fingerprint(snapshot))
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        if len(raw) > min(MAX_JSON, remaining):
            raise ValueError("工程数据超出大小限制")
        out.writestr("studio.json", raw)


def _validate_media(snapshot):
    outputs = snapshot["outputs"]
    for row in (*outputs.get("video_generation", []), *snapshot.get("video_versions", [])):
        if not row["video_url"].startswith(("studio-clip://", "mock://")):
            raise ValueError("只支持项目内原片")
    for entry in [*snapshot.get("reviews", []), *(row.get("review", {}) for row in
                  (*outputs.get("video_generation", []), *snapshot.get("video_versions", [])))]:
        if "ranges" in entry and (not isinstance(entry["ranges"], list) or not 1 <= len(entry["ranges"]) <= 60
                or any(not isinstance(span, list) or len(span) != 2 or
                       not all(type(t) in (float, int) for t in span) or not 0 <= span[0] < span[1] <= 3600
                       for span in entry["ranges"])):
            raise ValueError("工程审片区间无效")
    for row in snapshot.get("asset_clips", []):
        if not row["video_url"].startswith("studio-clip://") or not isinstance(row["items"], list):
            raise ValueError("独立短片必须来自本项目")
    for row in (*outputs.get("voiceover", []), *snapshot.get("voice_versions", []),
                *snapshot.get("voice_approvals", {}).values()):
        if "wav_frames" in row and (type(row["wav_frames"]) is not int or not 0 < row["wav_frames"] <= 60 * SPEECH_RATE):
            raise ValueError("工程试听采样数无效")
        if row.get("review") and row["review"].get("wav_frames") != row.get("wav_frames"):
            raise ValueError("工程试听与验收采样数不一致")
    for row in outputs.get("voiceover", []):
        if row["audio_url"] and not row["audio_url"].startswith(("studio-speech://", "mock://")):
            raise ValueError("只支持项目内旁白")
    voices = {r.get("version_id") for r in outputs.get("voiceover", [])}
    for row in snapshot.get("voice_versions", []):
        if (not row["audio_url"].startswith("studio-speech://") or
                not re.fullmatch(r"[a-f0-9]{32}", row["version_id"]) or row["version_id"] in voices or
                type(row["scene_index"]) is not int or not 1 <= row["scene_index"] <= snapshot["settings"]["scene_count"] or
                type(row["version_number"]) is not int or row["version_number"] < 1 or
                not isinstance(row["text"], str) or not 0 < row["duration"] <= 60):
            raise ValueError("工程试听版本无效")
        voices.add(row["version_id"])
    for row in outputs.get("generate_ref_images", []):
        for uri in [row["first_frame_url"], row.get("last_frame_url"), *row.get("reference_urls", [])]:
            if uri and not uri.startswith(("studio-reference://", "mock://")):
                raise ValueError("只支持项目内参考帧")
    for track in outputs.get("timeline", []):
        if not track["clip"].startswith(("studio-clip://", "mock://")) or (
                track.get("audio") and not track["audio"].startswith(("studio-speech://", "mock://"))):
            raise ValueError("时间线包含项目外媒体")
        if not 0 <= track["start"] < track["end"] <= 1800:
            raise ValueError("时间线裁切范围无效")
    delivery = outputs.get("video_integration", {})
    if delivery and not delivery["simulated"]:
        if not re.fullmatch(r"[a-f0-9]{32}\.mp4", delivery["video_key"]) or (
                delivery.get("subtitle_key") and not re.fullmatch(r"[a-f0-9]{32}\.srt", delivery["subtitle_key"])):
            raise ValueError("工程成片或字幕编号无效")
    if snapshot["valid"].get("video_integration") and delivery.get("timeline_hash"):
        if not snapshot["valid"].get("timeline") or fingerprint(outputs["timeline"]) != delivery["timeline_hash"]:
            raise ValueError("交付记录与时间线版本不符")


def _validate(snapshot):
    if set(snapshot) - FIELDS or not {"title", "outputs", "settings", "valid", "assets"} <= snapshot.keys():
        raise ValueError("工程字段不完整或包含运行状态")
    if not isinstance(snapshot["title"], str) or not 1 <= len(snapshot["title"]) <= 80:
        raise ValueError("工程名称无效")
    settings = Settings.model_validate(snapshot["settings"])
    snapshot["settings"] = settings.model_dump()
    cards = TypeAdapter(list[AssetCard]).validate_python(snapshot["assets"])
    if len({c.id for c in cards}) != len(cards) or any(not c.id for c in cards):
        raise ValueError("工程素材编号缺失或重复")
    for selection in snapshot.get("selections", []):
        SavedSelection.model_validate({k: v for k, v in selection.items() if k not in {"id", "cards"}})
        if [c["id"] for c in selection["cards"]] != selection["card_ids"]:
            raise ValueError("工程选材顺序不一致")
    if not isinstance(snapshot.get("memory", []), list) or any(
            not isinstance(m, str) or len(m) > 300 for m in snapshot.get("memory", [])):
        raise ValueError("项目记忆格式有误")
    for note, meta in snapshot.get("memory_context", {}).items():
        if note not in snapshot["memory"] or any(type(i) is not int or not 1 <= i <= 60 for i in meta["scene_indexes"]):
            raise ValueError("项目记忆范围无效")
    outputs = snapshot["outputs"]
    if set(outputs) - BY_ID.keys():
        raise ValueError("工程步骤不受支持")
    if "key_elements" in outputs:
        TypeAdapter(list[KeyElement]).validate_python(outputs["key_elements"])
    if "storyboard" in outputs:
        shots = TypeAdapter(list[StoryboardScene]).validate_python(outputs["storyboard"])
        if [s.scene_index for s in shots] != list(range(1, settings.scene_count + 1)):
            raise ValueError("工程分镜编号不完整")
        if sum(s.duration for s in shots) != settings.duration_seconds:
            raise ValueError("工程分镜总时长有误")
    if "asset_binding" in outputs:
        TypeAdapter(list[ShotAssets]).validate_python(outputs["asset_binding"])
    if snapshot.get("edit_decision"):
        edit = EditDecision.model_validate({k: v for k, v in snapshot["edit_decision"].items() if k != "id"})
        if (not edit.cuts or sum(c.duration for c in edit.cuts) > 1800 or
                any(c.scene_index > settings.scene_count for c in edit.cuts)):
            raise ValueError("工程剪辑范围无效")
    for key, ids in snapshot["valid"].items():
        if key not in BY_ID or (ids and key not in outputs):
            raise ValueError("工程步骤状态无效")
        available = {0}
        if BY_ID[key].scope == "scene":
            available = {r["scene_index"] for r in outputs.get(key, [])}
            if (not available.issubset(range(1, settings.scene_count + 1)) or
                    len(available) != len(outputs.get(key, []))):
                raise ValueError("工程镜头编号超出范围")
        if not set(ids) <= available or ids != sorted(set(ids)):
            raise ValueError("工程镜头状态有误")
    _validate_media(snapshot)


def restore(store, source, validate_view):
    """Materialize a new project. No archive-supplied path is extracted as-is."""
    project, root = uuid4().hex, store.path.parent
    placed = []
    try:
        with ZipFile(source) as bundle, TemporaryDirectory(dir=root) as tmp:
            names = bundle.namelist()
            if len(names) > MAX_FILES + 1 or len(set(names)) != len(names) or "studio.json" not in names:
                raise ValueError("工程包目录有误")
            if bundle.getinfo("studio.json").file_size > MAX_JSON:
                raise ValueError("工程说明文件过大")
            if any(item.flag_bits & 1 or item.compress_type != ZIP_STORED for item in bundle.infolist()):
                raise ValueError("请使用工作台直接导出的未加密工程包")
            meta = json.loads(bundle.read("studio.json"))
            snapshot = meta["project"]
            if meta.get("format") != FORMAT or meta["checksum"] != fingerprint(snapshot):
                raise ValueError("工程版本或内容校验失败")
            canvas = CanvasArchive.model_validate(snapshot.pop("canvas")) if "canvas" in snapshot else None
            _validate(snapshot)
            if canvas is not None:
                snapshot["canvas"] = canvas.model_dump()
            expected = local_paths(Path(tmp), project, snapshot)
            if set(meta["files"]) != set(expected) or set(names) != set(expected) | {"studio.json"}:
                raise ValueError("工程文件清单不匹配")
            remaining = MAX_BYTES - bundle.getinfo("studio.json").file_size
            for name, path in expected.items():
                limit = {"references": MAX_IMAGE_SIZE, "music": MAX_MUSIC_SIZE}.get(name.split("/")[0], MAX_BYTES)
                if bundle.getinfo(name).file_size > min(remaining, limit):
                    raise ValueError("工程包解压后过大")
                path.parent.mkdir(exist_ok=True, parents=True)
                with bundle.open(name) as src, path.open("xb") as dst:
                    info = copy_checked(src, dst, remaining)
                if info != meta["files"][name]:
                    raise ValueError("工程媒体校验不一致")
                remaining -= info["size"]
            _verify_evidence(snapshot, meta["files"])
            snapshot.pop("canvas", None)
            state = dict(locks={}, origins={}, memory=[], history=[])
            state.update(snapshot, id=project, revision=-1, run=None, logs=[], imported_revision=int(meta["revision"]))
            validate_view(state)
            for folder in ("footage", "references", "music"):
                directory = Path(tmp) / folder / project
                if directory.exists():
                    target = root / folder / project
                    if target.exists() or target.resolve() != root.resolve() / folder / project:
                        raise ValueError("无法分配新项目媒体目录")
                    target.parent.mkdir(exist_ok=True)
                    directory.rename(target)
                    placed.append(target)
            saved = store.save(state, "从本地工程包恢复", canvas=canvas)
            placed.clear()
            return saved
    except (BadZipFile, KeyError, TypeError, AttributeError, IndexError, RuntimeError, OSError,
            UnicodeError, OverflowError) as exc:
        raise ValueError("无法读取工程包，请检查文件格式和内容") from exc
    finally:
        for folder in placed:
            if folder.parent.parent == root and folder.name == project:
                shutil.rmtree(folder, ignore_errors=True)
