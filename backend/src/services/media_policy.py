"""Per-execution limits for billable requests, shared by concurrent shot workers."""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Literal


class MediaPolicyError(RuntimeError):
    """Generation was refused before a billable request left the process."""


class IncompleteImagePair(ValueError):
    """Keep the downloaded frame available without marking the shot complete."""

    def __init__(self, first: str, detail: str = ""):
        self.first = first
        super().__init__("首尾帧未收齐，已保留一张图，可在参考帧日志中下载。未自动补图，请先核对供应商记录。" + detail)


@dataclass
class MediaBudget:
    approved: dict[str, int] | None = None
    studio_limits: dict[str, int] | None = None
    _used: dict[str, int] = field(default_factory=lambda: {"image": 0, "video": 0})
    _lock: Lock = field(default_factory=Lock)

    def check(self, kind: Literal["image", "video"], count: int, *, reserve: bool = False) -> None:
        """Reserve maximum output before submission, including retries and partial responses."""
        if count < 1:
            raise ValueError("生成数量必须大于零")
        if kind == "image":
            switch, limit_key, default, label = "MEDIA_ALLOW_REAL_IMAGES", "MEDIA_MAX_REAL_IMAGES", 2, "图片"
        else:
            switch, limit_key, default, label = "MEDIA_ALLOW_REAL_VIDEO", "MEDIA_MAX_REAL_VIDEOS", 1, "视频"
        session = current_media_session()
        enabled = os.getenv(switch, "").strip().lower() in {"1", "true", "yes", "on"}
        if self.studio_limits is not None:
            limit = self.studio_limits.get(kind + "s", 0)
            enabled = limit > 0 and self.approved is not None
        else:
            try:
                limit = int(os.getenv(limit_key, str(default)))
            except ValueError as exc:
                raise MediaPolicyError(f"{limit_key} 必须是整数") from exc
        if (session and session.mock) or not enabled:
            raise MediaPolicyError(f"已禁止提交真实{label}生成请求")
        if self.approved is not None:
            limit = min(limit, self.approved.get(kind, 0))
        with self._lock:
            if self._used[kind] + count > limit:
                raise MediaPolicyError(
                    f"本轮真实{label}预算不足，上限 {limit}，已预留 {self._used[kind]}，还需 {count}"
                )
            if reserve:
                self._used[kind] += count


@dataclass(frozen=True)
class MediaSession:
    mock: bool
    frame_mode: str
    budget: MediaBudget
    studio: tuple[Path, str, str] | None = None
    mute: bool = False
    video_spec: tuple[str, str] | None = None


_session: ContextVar[MediaSession | None] = ContextVar("media_session", default=None)


def current_media_session() -> MediaSession | None:
    return _session.get()


@contextmanager
def media_session(mock: bool = True, frame_mode: str = "first_last_frame", *,
                  mute: bool = False,
                  video_spec: tuple[str, str] | None = None,
                  studio: tuple[Path, str, str] | None = None,
                  approved: dict[str, int] | None = None) -> Iterator[MediaSession]:
    if frame_mode not in {"first_frame_only", "first_last_frame", "reference_image"}:
        raise ValueError("不支持的媒体输入方式")
    parent = current_media_session()
    limits = None
    if studio and not mock:
        from services.studio_models import rack
        if rack.active:
            limits = rack.active.limits()
    session = MediaSession(
        mock=mock or bool(parent and parent.mock),
        frame_mode=frame_mode,
        budget=parent.budget if parent else MediaBudget(approved=approved, studio_limits=limits),
        studio=parent.studio if parent else studio,
        mute=mute or bool(parent and parent.mute),
        video_spec=parent.video_spec if parent and parent.video_spec else video_spec,
    )
    token = _session.set(session)
    try:
        yield session
    finally:
        _session.reset(token)


def selected_scene_indexes(indexes: list[int], targets: list[int]) -> set[int]:
    """Reject an invalid explicit scope before processing any shot."""
    available = set(indexes)
    if not available:
        raise ValueError("请先生成分镜")
    if len(available) != len(indexes):
        raise ValueError("分镜编号不能重复")
    missing = set(targets) - available
    if missing:
        raise ValueError(f"选中的分镜不存在 {sorted(missing)}")
    return set(targets) if targets else available
