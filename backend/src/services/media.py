"""Media adapter used by the workflow.

The default mock provider creates local JSON artifacts so Windows development
can exercise the full LangGraph pipeline without external video services.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from settings import get_settings


class MediaService:
    def __init__(self) -> None:
        app_settings = get_settings()
        self.settings = app_settings.media
        self.video_settings = app_settings.video
        self.image_settings = app_settings.image
        self.output_dir = self.settings.output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _artifact_url(self, path: Path) -> str:
        if self.settings.public_base_url:
            return f"{self.settings.public_base_url.rstrip('/')}/{path.name}"
        return path.resolve().as_uri()

    def _write_json(self, prefix: str, payload: dict[str, Any]) -> str:
        path = self.output_dir / f"{prefix}_{uuid4().hex[:10]}.json"
        with path.open("w", encoding="utf-8") as fd:
            json.dump(payload, fd, ensure_ascii=False, indent=2)
        return self._artifact_url(path)

    def generate_reference_image(self, *, scene_index: int, prompt: str, image_type: str) -> str:
        return self._write_json(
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
            "final_video",
            {
                "kind": "mock_final_video",
                "segments": video_segments,
                "storyboard": storyboard,
            },
        )

    def save_asset_library(self, *, payload: dict[str, Any]) -> dict[str, Any]:
        url = self._write_json("asset_library", payload)
        return {"url": url, "items": payload}


def get_media_service() -> MediaService:
    return MediaService()
