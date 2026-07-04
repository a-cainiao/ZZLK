"""Media adapter used by the workflow.

The default mock provider creates local JSON artifacts so Windows development
can exercise the full LangGraph pipeline without external video services.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel
from settings import get_settings


class MediaService:
    def __init__(self, overrides: Any | None = None) -> None:
        app_settings = get_settings()
        self.settings = app_settings.media
        self.video_settings = app_settings.video
        self.image_settings = app_settings.image
        override_data = _normalize_overrides(overrides)
        if override_data.get("video_model"):
            self.video_settings = self.video_settings.model_copy(update={"model": override_data["video_model"]})
        if override_data.get("image_model"):
            self.image_settings = self.image_settings.model_copy(update={"model": override_data["image_model"]})
        self.output_dir = self.settings.output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _artifact_url(self, path: Path) -> str:
        if self.settings.public_base_url:
            try:
                relative_path = path.resolve().relative_to(self.output_dir.resolve()).as_posix()
            except ValueError:
                relative_path = path.name
            return f"{self.settings.public_base_url.rstrip('/')}/{relative_path}"
        return path.resolve().as_uri()

    def _write_json(self, category: str, prefix: str, payload: dict[str, Any]) -> str:
        directory = self.output_dir / category
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{prefix}_{uuid4().hex[:10]}.json"
        with path.open("w", encoding="utf-8") as fd:
            json.dump(payload, fd, ensure_ascii=False, indent=2)
        logger.info(
            "媒体工件已写入 category={} kind={} path={}",
            category,
            payload.get("kind", "unknown"),
            path,
        )
        return self._artifact_url(path)

    def generate_reference_image(self, *, scene_index: int, prompt: str, image_type: str) -> str:
        return self._write_json(
            "reference_images",
            f"scene_{scene_index}_{image_type}",
            {
                "kind": "mock_reference_image",
                "scene_index": scene_index,
                "image_type": image_type,
                "prompt": prompt,
                "image_model": self.image_settings.model,
                "image_size": self.image_settings.size,
                "watermark": self.image_settings.watermark,
            },
        )

    def generate_video(
        self,
        *,
        scene_index: int,
        description: str,
        duration: int,
        reference_urls: list[str],
        first_frame_url: str | None = None,
        requirements: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        video_url = self._write_json(
            "video_segments",
            f"scene_{scene_index}_video",
            {
                "kind": "mock_video_segment",
                "scene_index": scene_index,
                "description": description,
                "duration": duration,
                "reference_urls": reference_urls,
                "first_frame_url": first_frame_url,
                "requirements": requirements or [],
                "metadata": metadata or {},
                "video_model": self.video_settings.model,
                "generation_mode": self.video_settings.generation_mode,
                "resolution": self.video_settings.resolution,
                "ratio": self.video_settings.ratio,
                "watermark": self.video_settings.watermark,
                "generate_audio": self.video_settings.generate_audio,
                "camera_fixed": self.video_settings.camera_fixed,
                "max_wait_time": self.video_settings.max_wait_time,
            },
        )
        last_frame_url = self._write_json(
            "video_frames",
            f"scene_{scene_index}_last_frame",
            {
                "kind": "mock_last_frame",
                "scene_index": scene_index,
                "source_video_url": video_url,
            },
        )
        return {"video_url": video_url, "last_frame_url": last_frame_url}

    def integrate_video(self, *, video_segments: list[dict[str, Any]], storyboard: list[dict[str, Any]]) -> str:
        return self._write_json(
            "final_videos",
            "final_video",
            {
                "kind": "mock_final_video",
                "segments": video_segments,
                "storyboard": storyboard,
            },
        )

    def save_asset_library(self, *, payload: dict[str, Any]) -> dict[str, Any]:
        url = self._write_json("asset_library", "asset_library", payload)
        return {"url": url, "items": payload}


def _normalize_overrides(overrides: Any | None) -> dict[str, Any]:
    if overrides is None:
        return {}
    if isinstance(overrides, BaseModel):
        return overrides.model_dump(exclude_none=True)
    if isinstance(overrides, dict):
        return {key: value for key, value in overrides.items() if value is not None}
    return {}


def get_media_service(overrides: Any | None = None) -> MediaService:
    return MediaService(overrides)
