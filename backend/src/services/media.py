"""Media adapter used by the workflow.

The default mock provider creates local JSON artifacts so Windows development
can exercise the full LangGraph pipeline without external video services.
"""
from __future__ import annotations

import json
import time
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel
from services.logging_utils import current_run_id
from services.object_storage import get_object_storage_service
from settings import get_settings


TERMINAL_SUCCESS_STATUSES = {"succeeded", "completed", "success"}
TERMINAL_FAILURE_STATUSES = {"failed", "expired", "canceled", "cancelled"}
PENDING_STATUSES = {"queued", "running", "pending", "pre-processing", "post-processing"}


@dataclass(frozen=True)
class ReferenceImageArtifact:
    url: str
    local_path: str = ""
    metadata_url: str = ""
    size: str = ""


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
        if self.settings.provider != "mock":
            self.output_dir.mkdir(parents=True, exist_ok=True)
        self._ark_client: Any | None = None
        self._object_storage = None
        self._fallback_run_scope = datetime.now(timezone.utc).strftime("manual_%Y%m%dT%H%M%S_%f")

    def _object_storage_service(self):
        if self._object_storage is None:
            self._object_storage = get_object_storage_service()
        return self._object_storage

    def _artifact_url(self, path: Path) -> str:
        object_storage = self._object_storage_service()
        if object_storage.oss_enabled:
            try:
                relative_path = path.resolve().relative_to(self.output_dir.resolve()).as_posix()
            except ValueError:
                relative_path = path.name
            return object_storage.upload_file(path, key=f"media/{relative_path}")
        if self.settings.public_base_url:
            try:
                relative_path = path.resolve().relative_to(self.output_dir.resolve()).as_posix()
            except ValueError:
                relative_path = path.name
            return f"{self.settings.public_base_url.rstrip('/')}/{relative_path}"
        return path.resolve().as_uri()

    def _run_scope(self) -> str:
        run_id = current_run_id()
        if not run_id or run_id == "-":
            return self._fallback_run_scope
        return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in run_id)

    @staticmethod
    def _mock_artifact_url(category: str, prefix: str) -> str:
        """Return an in-memory mock artifact identifier without touching disk."""
        return f"mock://{category}/{prefix}/{uuid4().hex}"

    def _category_directory(self, category: str, *, run_scoped: bool = False) -> Path:
        directory = self.output_dir / category
        if run_scoped:
            directory = directory / self._run_scope()
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _write_json(self, category: str, prefix: str, payload: dict[str, Any], *, run_scoped: bool = False) -> str:
        directory = self._category_directory(category, run_scoped=run_scoped)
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
        return self.generate_reference_image_artifact(
            scene_index=scene_index,
            prompt=prompt,
            image_type=image_type,
        ).url

    def generate_reference_image_artifact(
        self,
        *,
        scene_index: int,
        prompt: str,
        image_type: str,
        reference_urls: list[str] | None = None,
    ) -> ReferenceImageArtifact:
        if self.settings.provider == "volcengine":
            artifacts = self._generate_reference_images_with_volcengine(
                scene_index=scene_index,
                prompt=prompt,
                image_types=[image_type],
                reference_urls=reference_urls or [],
            )
            return artifacts[0]

        return ReferenceImageArtifact(
            url=self._mock_artifact_url("reference_images", f"scene_{scene_index}_{image_type}"),
        )

    def generate_reference_image_pair(
        self,
        *,
        scene_index: int,
        pair_prompt: str,
        first_frame_prompt: str,
        last_frame_prompt: str,
        reference_urls: list[str] | None = None,
    ) -> tuple[ReferenceImageArtifact, ReferenceImageArtifact | None]:
        reference_inputs = _valid_seedream_reference_inputs(reference_urls or [])[:13]
        if self.settings.provider != "volcengine" or self.image_settings.reference_pair_mode == "independent":
            first = self.generate_reference_image_artifact(
                scene_index=scene_index,
                prompt=first_frame_prompt,
                image_type="first_frame",
                reference_urls=reference_inputs[:14],
            )
            last = self.generate_reference_image_artifact(
                scene_index=scene_index,
                prompt=last_frame_prompt,
                image_type="last_frame",
                reference_urls=[first.url, *reference_inputs][:14],
            )
            return first, last

        try:
            artifacts = self._generate_reference_images_with_volcengine(
                scene_index=scene_index,
                prompt=pair_prompt,
                image_types=["first_frame", "last_frame"],
                reference_urls=reference_inputs,
                sequential=True,
                max_images=2,
            )
            if len(artifacts) >= 2:
                return artifacts[0], artifacts[1]
            if len(artifacts) == 1:
                logger.warning("Seedream 组图只返回 1 张，使用首帧作为尾帧参考重试 scene={}", scene_index)
                last = self.generate_reference_image_artifact(
                    scene_index=scene_index,
                    prompt=last_frame_prompt,
                    image_type="last_frame",
                    reference_urls=[artifacts[0].url, *reference_inputs][:14],
                )
                return artifacts[0], last
        except Exception as exc:
            logger.warning("Seedream 组图生成失败，回退单图生成 scene={} error={}", scene_index, exc)

        first = self.generate_reference_image_artifact(
            scene_index=scene_index,
            prompt=first_frame_prompt,
            image_type="first_frame",
            reference_urls=reference_inputs[:14],
        )
        last = self.generate_reference_image_artifact(
            scene_index=scene_index,
            prompt=last_frame_prompt,
            image_type="last_frame",
            reference_urls=[first.url, *reference_inputs][:14],
        )
        return first, last

    def _generate_reference_images_with_volcengine(
        self,
        *,
        scene_index: int,
        prompt: str,
        image_types: list[str],
        reference_urls: list[str],
        sequential: bool = False,
        max_images: int | None = None,
    ) -> list[ReferenceImageArtifact]:
        if not self.video_settings.api_key:
            raise RuntimeError("MEDIA_PROVIDER=volcengine requires VOLCENGINE_API_KEY or ARK_API_KEY")

        image_inputs = _valid_seedream_reference_inputs(reference_urls)[:14]
        payload = self._build_seedream_image_payload(
            prompt=prompt,
            reference_urls=image_inputs,
            sequential=sequential,
            max_images=max_images,
        )
        logger.info(
            "提交方舟图片生成请求 scene={} image_types={} model={} size={} references={} sequential={}",
            scene_index,
            image_types,
            payload["model"],
            payload["size"],
            len(image_inputs),
            sequential,
        )
        result = self._requests_generate_image(payload)
        items = _extract_image_items(result)
        if not items:
            raise RuntimeError(f"Volcengine image generation succeeded without image data: {result}")

        artifacts: list[ReferenceImageArtifact] = []
        for index, item in enumerate(items[: max_images or len(items)]):
            image_type = image_types[index] if index < len(image_types) else f"{image_types[0]}_{index + 1}"
            image_url = item.get("url", "")
            image_b64 = item.get("b64_json", "")
            local_path = ""
            output_url = image_url

            if image_url and self.image_settings.save_remote:
                saved_path = self._download_reference_image(
                    image_url=image_url,
                    prefix=f"scene_{scene_index}_{image_type}",
                )
                if saved_path:
                    local_path = str(saved_path)
                    output_url = self._artifact_url(saved_path)
            elif image_b64:
                saved_path = self._write_base64_image_file(
                    category="reference_images",
                    prefix=f"scene_{scene_index}_{image_type}",
                    image_b64=image_b64,
                    run_scoped=True,
                )
                local_path = str(saved_path)
                output_url = self._artifact_url(saved_path)

            metadata_url = self._write_json(
                "reference_images",
                f"scene_{scene_index}_{image_type}_metadata",
                {
                    "kind": "volcengine_reference_image",
                    "scene_index": scene_index,
                    "image_type": image_type,
                    "prompt": prompt,
                    "image_url": image_url,
                    "local_image_path": local_path,
                    "image_model": self.image_settings.model,
                    "image_size": self.image_settings.size,
                    "actual_size": item.get("size", ""),
                    "watermark": self.image_settings.watermark,
                    "request_payload": payload,
                    "sequence_index": index,
                    "raw": result,
                },
                run_scoped=True,
            )
            artifacts.append(
                ReferenceImageArtifact(
                    url=output_url,
                    local_path=local_path,
                    metadata_url=metadata_url,
                    size=item.get("size", ""),
                )
            )

        return artifacts

    def _build_seedream_image_payload(
        self,
        *,
        prompt: str,
        reference_urls: list[str],
        sequential: bool = False,
        max_images: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.image_settings.model,
            "prompt": prompt,
            "size": self.image_settings.size,
            "n": 1,
            "response_format": self.image_settings.response_format,
            "watermark": self.image_settings.watermark,
        }
        if reference_urls:
            payload["image"] = reference_urls
        if self.image_settings.output_format:
            payload["output_format"] = self.image_settings.output_format
        if self.image_settings.optimize_prompt_mode:
            payload["optimize_prompt_options"] = {"mode": self.image_settings.optimize_prompt_mode}
        if sequential:
            payload["sequential_image_generation"] = "auto"
            payload["sequential_image_generation_options"] = {"max_images": max_images or 2}
        return payload

    def _requests_generate_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        import requests

        response = requests.post(
            f"{self.video_settings.base_url.rstrip('/')}/images/generations",
            headers=self._ark_headers(),
            json=payload,
            timeout=120,
        )
        response.raise_for_status()
        return response.json()

    def _download_reference_image(self, *, image_url: str, prefix: str) -> Path | None:
        import requests

        try:
            response = requests.get(image_url, timeout=60)
            response.raise_for_status()
        except Exception as exc:
            logger.warning("参考图下载失败 url={} error={}", image_url, exc)
            return None

        suffix = Path(urlparse(image_url).path).suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}:
            output_format = (self.image_settings.output_format or "jpeg").lower()
            suffix = ".jpg" if output_format == "jpeg" else f".{output_format}"
        directory = self._category_directory("reference_images", run_scoped=True)
        path = directory / f"{prefix}_{uuid4().hex[:10]}{suffix}"
        path.write_bytes(response.content)
        logger.info("远程参考图已保存 path={}", path)
        return path

    def _write_base64_image_file(self, *, category: str, prefix: str, image_b64: str, run_scoped: bool = False) -> Path:
        directory = self._category_directory(category, run_scoped=run_scoped)
        path = directory / f"{prefix}_{uuid4().hex[:10]}.png"
        path.write_bytes(base64.b64decode(image_b64))
        logger.info("媒体图片已写入 category={} path={}", category, path)
        return path

    def _write_base64_image(self, *, category: str, prefix: str, image_b64: str) -> str:
        path = self._write_base64_image_file(category=category, prefix=prefix, image_b64=image_b64)
        return self._artifact_url(path)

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
        return {
            "video_url": self._mock_artifact_url("video_segments", f"scene_{scene_index}_video"),
            "last_frame_url": self._mock_artifact_url("video_frames", f"scene_{scene_index}_last_frame"),
        }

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
        video_url = self._archive_remote_media(
            video_url,
            category="video_segments",
            prefix=f"scene_{scene_index}_video",
        )
        if last_frame_url:
            last_frame_url = self._archive_remote_media(
                str(last_frame_url),
                category="video_frames",
                prefix=f"scene_{scene_index}_last_frame",
            )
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

    def _archive_remote_media(self, url: str, *, category: str, prefix: str) -> str:
        """Copy generated remote media into OSS when it is the selected store."""
        if not self._object_storage_service().oss_enabled:
            return url

        import requests

        try:
            response = requests.get(url, timeout=120)
            response.raise_for_status()
            suffix = Path(urlparse(url).path).suffix.lower() or ".bin"
            directory = self._category_directory(category, run_scoped=True)
            path = directory / f"{prefix}_{uuid4().hex[:10]}{suffix}"
            path.write_bytes(response.content)
            logger.info("生成媒体已归档到本地，准备上传 OSS path={}", path)
            return self._artifact_url(path)
        except Exception as exc:
            logger.warning("生成媒体归档到 OSS 失败，保留供应商 URL url={} error={}", url, exc)
            return url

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
        if self.settings.provider == "mock":
            return self._mock_artifact_url("final_videos", "final_video")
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
        if self.settings.provider == "mock":
            return {"url": self._mock_artifact_url("asset_library", "asset_library"), "items": payload}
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


def _is_seedream_reference_input(url: str | None) -> bool:
    if not url:
        return False
    lowered = url.strip().lower()
    return lowered.startswith(("http://", "https://", "data:image/"))


def _valid_seedream_reference_inputs(items: list[str]) -> list[str]:
    return _dedupe([item for item in items if _is_seedream_reference_input(item)])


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
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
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


def _extract_image_items(data: dict[str, Any]) -> list[dict[str, str]]:
    raw_items = data.get("data") if isinstance(data, dict) else None
    source_items = raw_items if isinstance(raw_items, list) else [data]
    items: list[dict[str, str]] = []
    for raw_item in source_items:
        if not isinstance(raw_item, dict):
            continue
        image_url = _extract_image_url(raw_item)
        image_b64 = _extract_image_b64(raw_item)
        if not image_url and not image_b64:
            continue
        items.append(
            {
                "url": image_url or "",
                "b64_json": image_b64 or "",
                "size": str(raw_item.get("size") or ""),
            }
        )
    return items


def _extract_image_url(data: dict[str, Any]) -> str | None:
    for path in [
        "data.0.url",
        "data.0.image_url",
        "data.0.image",
        "output.url",
        "output.image_url",
        "result.url",
        "result.image_url",
        "url",
        "image_url",
    ]:
        value = _deep_get(data, path)
        if value:
            return str(value)
    return None


def _extract_image_b64(data: dict[str, Any]) -> str | None:
    for path in [
        "data.0.b64_json",
        "data.0.b64",
        "output.b64_json",
        "result.b64_json",
        "b64_json",
    ]:
        value = _deep_get(data, path)
        if value:
            return str(value)
    return None
