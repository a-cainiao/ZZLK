"""Inspect the media of a portable snapshot and restore only verified original bytes."""
from __future__ import annotations

import hashlib
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from services.studio_bundle import MAX_BYTES, MAX_FILES, FileEvidence, copy_checked, file_evidence, local_paths, snapshot_of
from services.studio_runtime import Conflict, fingerprint


class FileChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=128)
    receipt: str = Field(pattern="^[0-9a-f]{64}$")


class RestoreSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt = Field(ge=0)
    items: list[FileChoice] = Field(min_length=1, max_length=MAX_FILES)


def _inventory(root, state, canvas):
    snapshot = snapshot_of(state, canvas=canvas)
    paths = local_paths(root, state["id"], snapshot)
    return paths, file_evidence(snapshot, paths)


def _inspect(root: Path, state: dict, name: str, path: Path, record: FileEvidence):
    """Always hash the actual bytes on an explicit check, including same-size changes."""
    status, size, digest = "missing", 0, ""
    try:
        expected = root.resolve() / name.partition("/")[0] / state["id"] / path.name
        if path.is_symlink() or path.resolve() != expected or path.exists() and not path.is_file():
            status = "unavailable"
        elif path.is_file():
            size = path.stat().st_size
            with path.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            status = "ok" if size and record.matches(dict(size=size, sha256=digest)) else "changed"
    except (OSError, RuntimeError):
        status = "unavailable"
    if record.conflict:
        status = "conflict"
    receipt = ""
    if status in {"missing", "changed"} and record.sha256 and max(size, record.size or 0) <= MAX_BYTES:
        receipt = fingerprint([state["id"], state["revision"], name, record.sha256, status, size, digest])
    return dict(name=name, label=record.label or "工程媒体", size=size, status=status,
                sha256=record.sha256, receipt=receipt)


def audit(root, state, *, canvas=None):
    """Report the same references used by ZIP export, without modifying the project."""
    paths, records = _inventory(root, state, canvas)
    issues, total, verified = [], 0, 0
    for name, path in sorted(paths.items()):
        entry = _inspect(root, state, name, path, records[name])
        total += entry["size"]
        if entry["status"] != "ok":
            issues.append(entry)
        elif entry["sha256"]:
            verified += 1
    return dict(revision=state["revision"], count=len(paths), total_bytes=total, verified=verified,
                unchecked=len(paths) - verified - len(issues), issues=issues,
                over_limit=total > MAX_BYTES or len(paths) > MAX_FILES)


def _extract(source, archive, name, target, record, remaining):
    """Trust the project's digest, never an uploaded archive's index."""
    limit = min(record.size or MAX_BYTES, remaining)
    with target.open("xb") as out:
        if archive:
            try:
                item = archive.getinfo(name)
            except KeyError:
                raise ValueError(f"备份中缺少{record.label} · {name}，未补回任何文件") from None
            if item.flag_bits & 1 or item.compress_type != ZIP_STORED or item.file_size > limit:
                raise ValueError("请检查文件大小并使用工作台导出的未加密工程包")
            with archive.open(item) as stream:
                info = copy_checked(stream, out, limit)
        else:
            info = copy_checked(source, out, limit)
    if not record.sha256 or not record.matches(info):
        raise ValueError(f"{record.label}与项目记录的原件不一致，未替换。请核对版本和 SHA-256")
    return info["size"]


def _revision_guard(root, state, choice, path, record):
    current = _inspect(root, state, choice.name, path, record)
    if current["receipt"] != choice.receipt:
        raise Conflict("原文件状态已变化，请重新检查工程文件")
    return current["status"]


def _stamp(path):
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _stage(root, state, items, source, archive, stack, *, canvas):
    paths, records = _inventory(root, state, canvas)
    if len({item.name for item in items}) != len(items) or any(item.name not in paths for item in items):
        raise ValueError("请先检查工程文件，选择本项目可补回的原件，每个文件只选一次")
    remaining = MAX_BYTES
    staged, folders = {}, {}
    for choice in items:
        path, record = paths[choice.name], records[choice.name]
        status = _revision_guard(root, state, choice, path, record)
        if path.parent not in folders:
            path.parent.mkdir(parents=True, exist_ok=True)
            folders[path.parent] = Path(stack.enter_context(TemporaryDirectory(dir=path.parent)))
        incoming = folders[path.parent] / path.name
        remaining -= _extract(source, archive, choice.name, incoming, record, remaining)
        staged[path] = incoming, status
    # No project files have been touched yet. Verify again after the upload
    # and stage a separate backup of each displaced file on the same volume.
    publish = []
    for choice in items:
        path, record = paths[choice.name], records[choice.name]
        incoming, status = staged[path]
        stamp = _stamp(path)
        _revision_guard(root, state, choice, path, record)
        saved = None
        if status == "changed":
            saved = path.with_name(f"{path.name}.{uuid4().hex}.bak")
            with path.open("rb") as old, (incoming.parent / saved.name).open("xb") as backup:
                copy_checked(old, backup, MAX_BYTES)
        publish.append((incoming, path, stamp, saved))
    return publish


def _commit(studio, state, files):
    """Commit one history entry. Roll back all the moves on write or commit failure."""
    backups = [saved for _, _, _, saved in files if saved]
    label = f"补回 {len(files)} 个工程文件" if len(files) > 1 else "补回原件 · " + files[0][1].name
    if backups:
        label += " · 已保留异常副本 " + (backups[0].name if len(backups) == 1 else f"{len(backups)} 份")
    with ExitStack() as rollback:
        def publish():
            for incoming, path, stamp, saved in files:
                if _stamp(path) != stamp or path.resolve() != path.absolute():
                    raise Conflict("原文件状态已变化，请重新检查工程文件")
                if saved:
                    (incoming.parent / saved.name).replace(saved)
                try:
                    incoming.replace(path)
                except OSError:
                    if saved:
                        saved.unlink(missing_ok=True)
                    raise
                if saved:
                    rollback.callback(saved.replace, path)
                else:
                    rollback.callback(path.unlink, missing_ok=True)
        studio.store.save(state, label, finish=True, publish=publish)
        rollback.pop_all()


def restore_files(studio, project, selection: RestoreSelection, source, archive):
    """Repair selected original bytes without adopting new takes or scheduling work."""
    root = studio.store.path.parent.resolve()
    with studio.runtime.recovery_lease(project):
        # Do not save transient diagnostics from Harness.get over a durable
        # approval. Restoring the identical bytes can make it valid again.
        state = studio.store.get(project)
        if selection.revision != state["revision"]:
            raise Conflict("项目版本已变化，请重新检查工程文件")
        if not archive and len(selection.items) != 1:
            raise ValueError("补回多个文件时请选择工作台导出的 ZIP 工程包")
        try:
            with ExitStack() as stack:
                backup = stack.enter_context(ZipFile(source)) if archive else None
                if backup:
                    names = backup.namelist()
                    if len(names) > MAX_FILES + 1 or len(set(names)) != len(names) or "studio.json" not in names:
                        raise ValueError("备份工程包目录有误，请选择工作台导出的 ZIP 工程包")
                files = _stage(root, state, selection.items, source, backup, stack,
                               canvas=studio.store.canvas.archive(project))
                studio.recheck_restored_sources(state, {item.name for item in selection.items})
                _commit(studio, state, files)
        except (BadZipFile, OSError, EOFError, NotImplementedError) as exc:
            raise ValueError("无法读取备份或写入原件，请检查文件格式和存储空间") from exc
    return studio.get(project)
