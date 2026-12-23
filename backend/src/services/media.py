"""Media adapter used by the workflow.

The mock provider creates in-memory URLs without submitting generation requests.
"""
from __future__ import annotations

import json
import time
import base64
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel
from services.logging_utils import current_run_id
from services.media_policy import IncompleteImagePair, MediaBudget, current_media_session
from services.object_storage import get_object_storage_service
from services.studio_assets import MAX_BOUND_REFERENCES
from services import seedream
from services.seedance import validate_spec
from services.video_cost import cost_fen
from settings import get_settings
from services.studio_runtime import current_operation


TERMINAL_SUCCESS_STATUSES = {"succeeded", "completed", "success"}
TERMINAL_FAILURE_STATUSES = {"failed", "expired", "canceled", "cancelled"}
PENDING_STATUSES = {"queued", "running", "pending", "pre-processing", "post-processing"}


class SeedreamRequestError(ValueError):
    """A provider rejection with a safe message for the project history."""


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
        session = current_media_session()
        self.budget = session.budget if session else MediaBudget()
        self.studio = session.studio if session and not session.mock else None
        profile = None
        if self.studio:
            from services.studio_models import PROVIDERS, rack
            profile = rack.active
            if profile:
                self.settings = self.settings.model_copy(update={"provider": "volcengine"})
                self.video_settings = self.video_settings.model_copy(update={
                    "api_key": profile.media_key, "base_url": PROVIDERS["volcengine"][1],
                    "model": profile.preferences.video_model,
                })
                self.image_settings = self.image_settings.model_copy(update={"model": profile.preferences.image_model})
            self.video_settings = self.video_settings.model_copy(update={
                "ratio": self.studio[2], "generation_mode": session.frame_mode, "callback_url": None,
                "generate_audio": self.video_settings.generate_audio and not session.mute,
            })
        if (session and session.mock) or override_data.get("provider") == "mock":
            self.settings = self.settings.model_copy(update={"provider": "mock"})
        if session and session.frame_mode != "reference_image":
            self.image_settings = self.image_settings.model_copy(update={"reference_frame_mode": session.frame_mode})
        if override_data.get("video_model"):
            self.video_settings = self.video_settings.model_copy(update={"model": override_data["video_model"]})
        if session and session.video_spec:
            model, resolution = session.video_spec
            validate_spec(model, resolution)
            self.video_settings = self.video_settings.model_copy(update={"model": model, "resolution": resolution})
        if override_data.get("image_model"):
            self.image_settings = self.image_settings.model_copy(update={"model": override_data["image_model"]})
        if self.settings.provider == "volcengine" and seedream.single_output(self.image_settings.model):
            options = {"reference_pair_mode": "independent"}
            if self.studio and profile:
                # Keep the image in the response. No second network hop or expiring URL.
                options["response_format"] = "b64_json"
            self.image_settings = self.image_settings.model_copy(update=options)
        self.output_dir = self.settings.output_dir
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
        last_frame_prompt: str | Callable[[list[str]], str],
        reference_urls: list[str] | None = None,
    ) -> tuple[ReferenceImageArtifact, ReferenceImageArtifact | None]:
        reference_inputs = _dedupe(reference_urls or [])
        if self.settings.provider == "volcengine" and not self.studio:
            reference_inputs = _valid_seedream_reference_inputs(reference_inputs)
        single = seedream.single_output(self.image_settings.model)
        if self.settings.provider == "volcengine" and single:
            seedream.check_references(self.image_settings.model, len(reference_inputs), needs_tail=True)
            # Reserve each actual POST once, but refuse a pair before billing its first half.
            self.budget.check("image", 2)
        reference_inputs = reference_inputs[:MAX_BOUND_REFERENCES]

        def generate_tail(first_url: str) -> ReferenceImageArtifact:
            # A content-addressed first frame can be the same image as a bound asset.
            # Resolve numbering only after we know the exact ordered inputs.
            urls = _dedupe([first_url, *reference_inputs])
            prompt = last_frame_prompt(urls) if callable(last_frame_prompt) else last_frame_prompt
            return self.generate_reference_image_artifact(
                scene_index=scene_index, prompt=prompt, image_type="last_frame", reference_urls=urls,
            )

        if self.settings.provider != "volcengine" or single or self.image_settings.reference_pair_mode == "independent":
            first = self.generate_reference_image_artifact(
                scene_index=scene_index,
                prompt=first_frame_prompt,
                image_type="first_frame",
                reference_urls=reference_inputs,
            )
            try:
                last = generate_tail(first.url)
            except Exception as exc:
                if self.studio:
                    raise IncompleteImagePair(first.url, str(exc) if isinstance(exc, SeedreamRequestError) else "") from None
                raise
            return first, last

        # A timeout leaves the provider's charge unknown. Only a confirmed partial
        # response is eligible for a separate, independently budgeted request.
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
        first = artifacts[0]
        if self.studio:
            raise IncompleteImagePair(first.url)
        logger.warning("Seedream 组图只返回 1 张，检查补图预算 scene={}", scene_index)
        last = generate_tail(first.url)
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

        seedream.check_references(self.image_settings.model, len(set(reference_urls)), needs_tail=False)
        if self.studio:
            from services.studio_generation import image_input
            reference_urls = [image_input(*self.studio[:2], url) for url in _dedupe(reference_urls)]
        image_inputs = _valid_seedream_reference_inputs(reference_urls)[:14]
        payload = self._build_seedream_image_payload(
            prompt=prompt,
            reference_urls=image_inputs,
            sequential=sequential,
            max_images=max_images,
        )
        logger.info(
            "准备图片请求 scene={} image_types={} model={} size={} references={} sequential={}",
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
            if self.studio:
                raise ValueError("图片服务未返回可保存的图片，请先核对供应商记录。")
            raise RuntimeError(f"Volcengine image generation succeeded without image data: {result}")

        artifacts: list[ReferenceImageArtifact] = []
        for index, item in enumerate(items[: max_images or len(image_types)]):
            image_type = image_types[index] if index < len(image_types) else f"{image_types[0]}_{index + 1}"
            image_url = item.get("url", "")
            image_b64 = item.get("b64_json", "")
            if self.studio:
                from services.studio_generation import store_generated_image
                try:
                    uri = store_generated_image(*self.studio[:2], image_url, image_b64)
                except Exception:
                    if artifacts:
                        raise IncompleteImagePair(artifacts[0].url) from None
                    raise ValueError("服务已返回结果，但图片未能保存。请先核对供应商记录，避免重复计费。") from None
                artifacts.append(ReferenceImageArtifact(url=uri, size=item.get("size", "")))
                if op := current_operation():
                    op.saved(uri)
                continue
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
        model = self.image_settings.model
        single = seedream.single_output(model)
        seedream.check_references(model, len(reference_urls), needs_tail=False)
        if single and sequential:
            raise ValueError("当前图片模型仅支持单图输出，首尾帧需分两次生成。")
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "size": seedream.image_size(model, self.image_settings.size, self.studio[2] if self.studio else None),
            "response_format": self.image_settings.response_format,
            "watermark": self.image_settings.watermark,
        }
        if reference_urls:
            payload["image"] = reference_urls[0] if single and len(reference_urls) == 1 else reference_urls
        if self.image_settings.output_format and not model.startswith("doubao-seedream-4-"):
            payload["output_format"] = self.image_settings.output_format
        if single:
            if self.image_settings.optimize_prompt_mode == "fast" and model.startswith("doubao-seedream-5-0-pro-"):
                payload["optimize_prompt_options"] = {"mode": "fast"}
            return payload
        payload["n"] = 1
        if self.image_settings.optimize_prompt_mode:
            payload["optimize_prompt_options"] = {"mode": self.image_settings.optimize_prompt_mode}
        if sequential:
            payload["sequential_image_generation"] = "auto"
            payload["sequential_image_generation_options"] = {"max_images": max_images or 2}
        elif self.studio:
            payload["sequential_image_generation"] = "disabled"
        return payload

    def _requests_generate_image(self, payload: dict[str, Any]) -> dict[str, Any]:
        import requests

        sequence = payload.get("sequential_image_generation_options", {})
        count = sequence.get("max_images", payload.get("n", 1))
        self.budget.check("image", count, reserve=True)
        if self.studio and (op := current_operation()):
            op.before_send("image", count)
        try:
            response = requests.post(
                f"{self.video_settings.base_url.rstrip('/')}/images/generations",
                headers=self._ark_headers(),
                json=payload,
                timeout=120,
                allow_redirects=False,
            )
            if self.studio:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                error = data.get("error") if isinstance(data, dict) else None
                if response.status_code != 200 or error:
                    raise SeedreamRequestError(seedream.image_problem(
                        response.status_code, error, response.headers.get("X-Request-Id")
                    ))
                if not isinstance(data, dict):
                    raise ValueError("图片服务响应格式异常，可能已计费。请核对供应商记录，未自动重试。")
                return data
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if self.studio:
                raise ValueError("生图请求结果不明，可能已计费，未自动重试。请先核对供应商记录。") from None
            raise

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
        last_frame_url: str | None = None,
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
                last_frame_url=last_frame_url,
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
        last_frame_url: str | None = None,
        requirements: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.video_settings.api_key:
            raise RuntimeError("MEDIA_PROVIDER=volcengine requires VOLCENGINE_API_KEY or ARK_API_KEY")

        if self.studio:
            from services.studio_generation import image_input
            if self.video_settings.generation_mode == "reference_image":
                if first_frame_url or last_frame_url or not 1 <= len(reference_urls) <= 9:
                    raise ValueError("多图参考需提供 1 到 9 张图片，不能与首尾帧同时使用")
                reference_urls = [image_input(*self.studio[:2], url) for url in reference_urls]
            else:
                first_frame_url = image_input(*self.studio[:2], first_frame_url or "")
                last_frame_url = (image_input(*self.studio[:2], last_frame_url or "")
                                  if self.video_settings.generation_mode == "first_last_frame" else None)
                reference_urls = []
        content = self._build_seedance_content(
            prompt=description,
            reference_urls=reference_urls,
            first_frame_url=first_frame_url,
            last_frame_url=last_frame_url,
        )
        payload = self._build_seedance_payload(content=content, duration=duration)
        logger.info(
            "准备视频任务 scene={} model={} mode={} resolution={} ratio={} duration={} references={}",
            scene_index,
            payload["model"],
            self.video_settings.generation_mode,
            payload.get("resolution"),
            payload.get("ratio"),
            payload.get("duration"),
            len(content) - 1,
        )

        if self.studio and (op := current_operation()):
            op.before_send("video", 1)
        create_result = self._ark_create_task(payload)
        task_id = _deep_get(create_result, "id") or _deep_get(create_result, "task_id") or _deep_get(create_result, "data.task_id")
        if not task_id:
            if self.studio:
                raise ValueError("方舟未返回视频任务编号，请先核对任务和账单，未自动重试。")
            raise RuntimeError(f"Volcengine video task creation did not return a task id: {create_result}")

        if self.studio and (op := current_operation()):
            op.received(task_id)
        logger.info("视频任务已提交 scene={} task_id={}", scene_index, task_id)
        try:
            result = self._ark_wait_for_task(str(task_id))
        except Exception as exc:
            if self.studio:
                raise ValueError(f"视频任务 {task_id} 未取得结果，请先到方舟核对任务状态，未自动重新提交") from exc
            raise
        video_url = _extract_video_url(result)
        if not video_url:
            if self.studio:
                raise ValueError(f"视频任务 {task_id} 已完成，但没有可用的原片链接。请核对原任务，未自动重试。")
            raise RuntimeError(f"Volcengine video task succeeded without video_url: {result}")

        last_frame_url = _deep_get(result, "content.last_frame_url") or _deep_get(result, "data.content.last_frame_url")
        if self.studio:
            # The workbench stores only its project-local media key, never a signed provider URL.
            from services.studio_generation import store_generated_clip
            try:
                clip = store_generated_clip(*self.studio[:2], video_url, duration)
            except Exception as exc:
                raise ValueError(f"视频任务 {task_id} 已完成，但文件导入失败，请核对原任务后再操作") from exc
            tokens = _deep_get(result, "usage.completion_tokens")
            if tokens is None:
                tokens = _deep_get(result, "data.usage.completion_tokens")
            metadata = {"actual_size": clip.get("size", ""), "sha256": clip["sha256"]}
            if type(tokens) is int and tokens >= 0:
                metadata.update(completion_tokens=tokens,
                                usage_fen=cost_fen(payload["model"], payload["resolution"], tokens))
            if op := current_operation():
                op.saved(clip["video_url"], metadata.get("usage_fen"), clip_result=metadata)
            return {"video_url": clip["video_url"], "task_id": task_id, "video_usage": metadata}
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
                "resolution": payload.get("resolution"),
                "ratio": payload.get("ratio"),
                "duration": payload.get("duration"),
                "generation_mode": self.video_settings.generation_mode,
                "requirements": requirements or [],
                "metadata": metadata or {},
            },
        }

    def recover_studio_clip(self, task_id: str, spec: dict) -> dict:
        """Read and archive an existing task. No creation or fallback submission."""
        if not self.studio or not self.video_settings.api_key or self.settings.provider != "volcengine":
            raise ValueError("请先在原账号配置媒体密钥。核对只查询原任务，不会创建视频")
        try:
            result = self._ark_get_task(task_id)
        except Exception:
            raise ValueError("未能查询原任务，请核对账号和任务状态。没有发起新任务") from None
        received = _deep_get(result, "id") or _deep_get(result, "task_id") or _deep_get(result, "data.id")
        if received and str(received) != task_id:
            raise ValueError("供应商返回了其他任务，未导入")
        status = str(_deep_get(result, "status") or _deep_get(result, "data.status") or "").lower()
        if status in TERMINAL_FAILURE_STATUSES:
            raise ValueError("原任务失败或已过期，请核对实际扣费后标记处理结果")
        url = _extract_video_url(result)
        if not url or status not in TERMINAL_SUCCESS_STATUSES:
            raise ValueError("原任务尚无可下载的结果，请稍后再核对")
        from services.studio_generation import store_generated_clip
        try:
            clip = store_generated_clip(*self.studio[:2], url, spec.get("request_duration", spec["duration"]))
        except Exception:
            raise ValueError("原任务已完成，下载或校验未成功。可以再次核对原任务") from None
        tokens = _deep_get(result, "usage.completion_tokens")
        if tokens is None:
            tokens = _deep_get(result, "data.usage.completion_tokens")
        usage = {"task_id": task_id, "actual_size": clip.get("size", ""), "sha256": clip["sha256"]}
        if type(tokens) is int and tokens >= 0:
            usage.update(completion_tokens=tokens, usage_fen=cost_fen(spec["model"], spec["resolution"], tokens))
        return dict(video_url=clip["video_url"], **usage)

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
        last_frame_url: str | None = None,
    ) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        mode = self.video_settings.generation_mode
        valid_refs = _dedupe(
            [url for url in [first_frame_url, last_frame_url, *reference_urls] if url and _is_remote_media_url(url)]
        )

        if mode == "text_only" or not valid_refs:
            return content
        if mode in {"first_frame_only", "first_last_frame"}:
            if _is_remote_media_url(first_frame_url) or last_frame_url:
                if first_frame_url and _is_remote_media_url(first_frame_url):
                    content.append(_image_content(first_frame_url, role="first_frame"))
                if mode == "first_last_frame" and last_frame_url and _is_remote_media_url(last_frame_url):
                    content.append(_image_content(last_frame_url, role="last_frame"))
            else:
                # Legacy requests used positional frame URLs without explicit roles.
                content.append(_image_content(valid_refs[0], role="first_frame"))
                if mode == "first_last_frame" and len(valid_refs) > 1:
                    content.append(_image_content(valid_refs[1], role="last_frame"))
            return content

        for url in valid_refs[:9]:
            content.append(_image_content(url, role="reference_image"))
        return content

    def _build_seedance_payload(self, *, content: list[dict[str, Any]], duration: int) -> dict[str, Any]:
        cfg = self.video_settings
        if cfg.model.startswith("doubao-seedance-2-0-") or (self.studio and cfg.generation_mode == "reference_image"):
            # The standalone API can delegate duration to Ark. The workbench always
            # uses an explicit, pre-priced duration and stores the original locally.
            seconds = duration if self.studio else duration or cfg.duration
            validate_spec(cfg.model, cfg.resolution, None if not self.studio and seconds == -1 else seconds)
            payload: dict[str, Any] = {"model": cfg.model, "content": content, "ratio": cfg.ratio, "duration": seconds,
                                       "generate_audio": cfg.generate_audio, "watermark": cfg.watermark, "resolution": cfg.resolution}
            if not self.studio:
                payload["return_last_frame"] = cfg.return_last_frame
                if cfg.service_tier != "default":
                    payload["service_tier"] = cfg.service_tier
                if cfg.callback_url:
                    payload["callback_url"] = cfg.callback_url
            return payload
        payload = {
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
        # Use a single POST. SDK retries or a second transport can duplicate a
        # successfully submitted task whose response was lost.
        return self._requests_create_task(payload)

    def _ark_get_task(self, task_id: str) -> dict[str, Any]:
        if self.studio:
            return self._requests_get_task(task_id)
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

        self.budget.check("video", 1, reserve=True)
        try:
            response = requests.post(
                f"{self.video_settings.base_url.rstrip('/')}/contents/generations/tasks",
                headers=self._ark_headers(),
                json=payload,
                timeout=60,
                allow_redirects=False,
            )
        except requests.RequestException:
            if self.studio:
                raise ValueError("视频提交结果未知，请先在方舟核对任务与账单，未自动重试。") from None
            raise
        if self.studio:
            status = response.status_code
            if not 200 <= status < 300:
                reason = {
                    400: "请核对清晰度、时长、提示词和参考图格式",
                    401: "请检查方舟密钥和接入区域",
                    403: "请检查账号是否已开通所选模型",
                    404: "请检查模型 ID 和接入区域",
                    429: "请求受到限流，请稍后核对方舟任务记录",
                }.get(status, "请先到方舟核对任务状态和账单")
                raise ValueError(f"方舟视频提交失败（HTTP {status}，{payload['model']} · {payload['resolution']}）。"
                                 f"{reason}，未自动重试。")
            try:
                result = response.json()
            except ValueError:
                result = None
            if not isinstance(result, dict):
                raise ValueError("未能解析视频提交回执，请先在方舟核对任务与账单，未自动重试。")
            return result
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


def get_media_service(
    overrides: Any | None = None, *, planned_images: int = 0, planned_videos: int = 0,
) -> MediaService:
    service = MediaService(overrides)
    if service.settings.provider == "volcengine":
        if planned_images:
            service.budget.check("image", planned_images)
        if planned_videos:
            service.budget.check("video", planned_videos)
    return service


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
