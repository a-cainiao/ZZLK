"""Media adapter used by the workflow.

The default mock provider creates local JSON artifacts so Windows development
can exercise the full LangGraph pipeline without external video services.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel
from settings import get_settings


TERMINAL_SUCCESS_STATUSES = {"succeeded", "completed", "success"}
TERMINAL_FAILURE_STATUSES = {"failed", "expired", "canceled", "cancelled"}
PENDING_STATUSES = {"queued", "running", "pending", "pre-processing", "post-processing"}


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
        self._ark_client: Any | None = None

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
        if self.settings.provider == "volcengine":
            return self._generate_video_with_volcengine(
                scene_index=scene_index,
                description=description,
                duration=duration,
                reference_urls=reference_urls,
                first_frame_url=first_frame_url,
                requirements=requirements,
                metadata=metadata,
            )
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

    def _generate_video_with_volcengine(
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
        if not self.video_settings.api_key:
            raise RuntimeError("MEDIA_PROVIDER=volcengine requires VOLCENGINE_API_KEY or ARK_API_KEY")

        content = self._build_seedance_content(
            prompt=description,
            reference_urls=reference_urls,
            first_frame_url=first_frame_url,
        )
        payload = self._build_seedance_payload(content=content, duration=duration)
        logger.info(
            "提交方舟视频生成任务 scene={} model={} mode={} ratio={} duration={} references={}",
            scene_index,
            payload["model"],
            self.video_settings.generation_mode,
            payload.get("ratio"),
            payload.get("duration"),
            len(content) - 1,
        )

        create_result = self._ark_create_task(payload)
        task_id = _deep_get(create_result, "id") or _deep_get(create_result, "task_id") or _deep_get(create_result, "data.task_id")
        if not task_id:
            raise RuntimeError(f"Volcengine video task creation did not return a task id: {create_result}")

        result = self._ark_wait_for_task(str(task_id))
        video_url = _extract_video_url(result)
        if not video_url:
            raise RuntimeError(f"Volcengine video task succeeded without video_url: {result}")

        last_frame_url = _deep_get(result, "content.last_frame_url") or _deep_get(result, "data.content.last_frame_url")
        return {
            "video_url": video_url,
            "last_frame_url": last_frame_url,
            "task_id": task_id,
            "raw": result,
            "request": {
                "model": payload.get("model"),
                "ratio": payload.get("ratio"),
                "duration": payload.get("duration"),
                "generation_mode": self.video_settings.generation_mode,
                "requirements": requirements or [],
                "metadata": metadata or {},
            },
        }

    def _build_seedance_content(
        self,
        *,
        prompt: str,
        reference_urls: list[str],
        first_frame_url: str | None,
    ) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        mode = self.video_settings.generation_mode
        valid_refs = _dedupe([url for url in [first_frame_url, *reference_urls] if _is_remote_media_url(url)])

        if mode == "text_only" or not valid_refs:
            return content
        if mode == "first_frame_only":
            content.append(_image_content(valid_refs[0], role="first_frame"))
            return content
        if mode == "first_last_frame":
            content.append(_image_content(valid_refs[0], role="first_frame"))
            if len(valid_refs) > 1:
                content.append(_image_content(valid_refs[1], role="last_frame"))
            return content

        for url in valid_refs[:9]:
            content.append(_image_content(url, role="reference_image"))
        return content

    def _build_seedance_payload(self, *, content: list[dict[str, Any]], duration: int) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.video_settings.model,
            "content": content,
            "return_last_frame": self.video_settings.return_last_frame,
            "ratio": self.video_settings.ratio,
            "duration": duration or self.video_settings.duration,
            "watermark": self.video_settings.watermark,
            "generate_audio": self.video_settings.generate_audio,
            "camera_fixed": self.video_settings.camera_fixed,
            "service_tier": self.video_settings.service_tier,
        }
        if self.video_settings.resolution:
            payload["resolution"] = self.video_settings.resolution
        if self.video_settings.callback_url:
            payload["callback_url"] = self.video_settings.callback_url
        return payload

    def _ark_client_instance(self) -> Any:
        if self._ark_client is None:
            try:
                from volcenginesdkarkruntime import Ark
            except ImportError:
                from volcenginesdkarkruntime._client import Ark

            self._ark_client = Ark(
                base_url=self.video_settings.base_url,
                api_key=self.video_settings.api_key,
            )
        return self._ark_client

    def _ark_create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._ark_client_instance().content_generation.tasks.create(**payload)
            return _to_plain_data(response)
        except Exception as sdk_error:
            logger.warning("方舟 SDK 创建视频任务失败，切换 requests fallback: {}", sdk_error)
            return self._requests_create_task(payload)

    def _ark_get_task(self, task_id: str) -> dict[str, Any]:
        try:
            response = self._ark_client_instance().content_generation.tasks.get(task_id=task_id)
            return _to_plain_data(response)
        except TypeError:
            response = self._ark_client_instance().content_generation.tasks.get(id=task_id)
            return _to_plain_data(response)
        except Exception as sdk_error:
            logger.warning("方舟 SDK 查询视频任务失败，切换 requests fallback: {}", sdk_error)
            return self._requests_get_task(task_id)

    def _requests_create_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        import requests

        response = requests.post(
            f"{self.video_settings.base_url.rstrip('/')}/contents/generations/tasks",
            headers=self._ark_headers(),
            json=payload,
            timeout=60,
        )
        response.raise_for_status()
        return response.json()

    def _requests_get_task(self, task_id: str) -> dict[str, Any]:
        import requests

        response = requests.get(
            f"{self.video_settings.base_url.rstrip('/')}/contents/generations/tasks/{task_id}",
            headers=self._ark_headers(),
            timeout=60,
        )
        if response.status_code == 404:
            response = requests.get(
                f"{self.video_settings.base_url.rstrip('/')}/contents/generations/tasks",
                headers=self._ark_headers(),
                params={"page_num": 1, "page_size": 1, "filter.task_ids": task_id},
                timeout=60,
            )
        response.raise_for_status()
        data = response.json()
        items = data.get("items") if isinstance(data, dict) else None
        if items:
            return items[0]
        return data

    def _ark_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.video_settings.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _ark_wait_for_task(self, task_id: str) -> dict[str, Any]:
        started_at = time.monotonic()
        interval = max(1, self.video_settings.poll_interval)
        while True:
            result = self._ark_get_task(task_id)
            status = str(_deep_get(result, "status") or _deep_get(result, "data.status") or "").lower()
            if status in TERMINAL_SUCCESS_STATUSES:
                logger.info("方舟视频生成成功 task_id={} usage={}", task_id, _deep_get(result, "usage"))
                return result
            if status in TERMINAL_FAILURE_STATUSES:
                raise RuntimeError(f"Volcengine video task {task_id} failed: {_deep_get(result, 'error') or result}")
            if time.monotonic() - started_at > self.video_settings.max_wait_time:
                raise TimeoutError(f"Volcengine video task {task_id} timed out after {self.video_settings.max_wait_time}s")
            if status and status not in PENDING_STATUSES:
                logger.warning("方舟视频任务返回未知状态 task_id={} status={}", task_id, status)
            time.sleep(interval)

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


def _image_content(url: str, *, role: str) -> dict[str, Any]:
    item: dict[str, Any] = {
        "type": "image_url",
        "image_url": {"url": url},
    }
    if role:
        item["role"] = role
    return item


def _is_remote_media_url(url: str | None) -> bool:
    if not url:
        return False
    lowered = url.strip().lower()
    return lowered.startswith(("http://", "https://", "asset://", "data:image/"))


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item not in seen:
            result.append(item)
            seen.add(item)
    return result


def _to_plain_data(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "dict"):
        return value.dict()
    try:
        return json.loads(json.dumps(value, default=lambda item: getattr(item, "__dict__", str(item))))
    except TypeError:
        return {"raw": str(value)}


def _deep_get(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
        if current is None:
            return None
    return current


def _extract_video_url(data: dict[str, Any]) -> str | None:
    for path in [
        "content.video_url",
        "data.content.video_url",
        "output.video_url",
        "result_url",
        "video_url",
    ]:
        value = _deep_get(data, path)
        if value:
            return str(value)
    return None
