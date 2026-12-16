"""Environment-based application settings."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from services.seedance import MINI


BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent


class LLMSettings(BaseModel):
    provider: Literal["mock", "openai", "dashscope", "volcengine", "kimi"] = "mock"
    model: str = "doubao-seed-2-0-pro-260215"
    base_url: str | None = None
    api_key: str | None = Field(default=None, repr=False)
    temperature: float = 0.5
    max_tokens: int | None = None


class MediaSettings(BaseModel):
    provider: Literal["mock", "dashscope", "volcengine"] = "mock"
    output_dir: Path = Field(default=PROJECT_ROOT / "runtime" / "media")
    public_base_url: str | None = None


class StorageSettings(BaseModel):
    provider: Literal["local", "mysql"] = "local"
    database_url: str = ""
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_database: str = "video_agent"
    mysql_user: str = "root"
    mysql_password: str | None = None


class ObjectStorageSettings(BaseModel):
    provider: Literal["local", "oss", "s3"] = "local"
    bucket: str = ""
    region: str = ""
    endpoint: str = ""
    access_key_id: str | None = None
    access_key_secret: str | None = None
    prefix: str = "video-agent"
    public_base_url: str | None = None
    use_cname: bool = False
    local_dir: Path = Field(default=PROJECT_ROOT / "runtime" / "objects")


class RedisSettings(BaseModel):
    url: str = "redis://localhost:6379/0"
    enabled: bool = False


class LoggingSettings(BaseModel):
    level: str = "INFO"
    dir: Path = Field(default=PROJECT_ROOT / "runtime" / "logs")
    to_file: bool = True
    max_bytes: int = 10 * 1024 * 1024
    backup_count: int = 5


class VideoGenerationSettings(BaseModel):
    model: str = MINI
    generation_mode: Literal["first_last_frame", "first_frame_only", "reference_image", "text_only"] = "first_last_frame"
    resolution: str = "480p"
    ratio: str = "16:9"
    duration: int = 5
    watermark: bool = False
    generate_audio: bool = True
    camera_fixed: bool = False
    max_wait_time: int = 900
    poll_interval: int = 10
    return_last_frame: bool = True
    service_tier: Literal["default", "flex"] = "default"
    callback_url: str | None = None
    api_key: str | None = Field(default=None, repr=False)
    base_url: str = "https://ark.cn-beijing.volces.com/api/v3"


class ImageGenerationSettings(BaseModel):
    model: str = "doubao-seedream-5-0-260128"
    size: str = "2K"
    response_format: Literal["url", "b64_json"] = "url"
    output_format: str | None = "jpeg"
    optimize_prompt_mode: Literal["standard", "fast"] | None = "standard"
    watermark: bool = False
    reference_count: int = 4
    reference_frame_mode: Literal["first_last_frame", "first_frame_only"] = "first_last_frame"
    reference_pair_mode: Literal["sequential_pair", "independent"] = "sequential_pair"
    save_remote: bool = True


class WorkflowSettings(BaseModel):
    max_retries: int = 3
    min_quality_score: float = 0.8
    default_duration: int = 5
    parallel_video_workers: int = Field(default=3, ge=1, le=16)
    wait_human_feedback: bool = False


class AppSettings(BaseModel):
    project_root: Path = PROJECT_ROOT
    backend_root: Path = BACKEND_ROOT
    llm: LLMSettings = Field(default_factory=LLMSettings)
    media: MediaSettings = Field(default_factory=MediaSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    object_storage: ObjectStorageSettings = Field(default_factory=ObjectStorageSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    video: VideoGenerationSettings = Field(default_factory=VideoGenerationSettings)
    image: ImageGenerationSettings = Field(default_factory=ImageGenerationSettings)
    workflow: WorkflowSettings = Field(default_factory=WorkflowSettings)


def _load_env_files() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv(BACKEND_ROOT / ".env", override=False)


def _env_str(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value


def _env_int(name: str, default: int) -> int:
    value = _env_str(name)
    return int(value) if value is not None else default


def _env_optional_int(name: str) -> int | None:
    value = _env_str(name)
    return int(value) if value is not None else None


def _env_float(name: str, default: float) -> float:
    value = _env_str(name)
    return float(value) if value is not None else default


def _env_bool(name: str, default: bool) -> bool:
    value = _env_str(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_path(name: str, default: Path) -> Path:
    value = _env_str(name)
    path = Path(value) if value else default
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _llm_api_key(provider: str) -> str | None:
    provider_env = {
        "dashscope": "DASHSCOPE_API_KEY",
        "volcengine": "VOLCENGINE_API_KEY",
        "kimi": "KIMI_API_KEY",
        "openai": "OPENAI_API_KEY",
    }
    env_name = provider_env.get(provider)
    value = _env_str(env_name) if env_name else None
    if provider == "volcengine":
        return value or _env_str("ARK_API_KEY")
    return value


def _llm_base_url(provider: str) -> str | None:
    provider_env = {
        "dashscope": "DASHSCOPE_BASE_URL",
        "volcengine": "VOLCENGINE_BASE_URL",
        "kimi": "KIMI_BASE_URL",
        "openai": "OPENAI_BASE_URL",
    }
    default_by_provider = {
        "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "volcengine": "https://ark.cn-beijing.volces.com/api/v3",
        "openai": "https://api.openai.com/v1",
    }
    env_name = provider_env.get(provider)
    return _env_str(env_name, default_by_provider.get(provider)) if env_name else None


def _llm_default_model(provider: str) -> str:
    return {
        "dashscope": "qwen-plus",
        "volcengine": "doubao-seed-2-0-pro-260215",
        "openai": "gpt-4.1-mini",
        "kimi": "moonshot-v1-8k",
    }.get(provider, "doubao-seed-2-0-pro-260215")


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    _load_env_files()
    llm_provider = _env_str("LLM_PROVIDER", "mock") or "mock"

    llm = LLMSettings(
        provider=llm_provider,
        model=_env_str("LLM_MODEL", _llm_default_model(llm_provider)),
        base_url=_llm_base_url(llm_provider),
        api_key=_llm_api_key(llm_provider),
        temperature=_env_float("LLM_TEMPERATURE", 0.5),
        max_tokens=_env_optional_int("LLM_MAX_TOKENS"),
    )

    media = MediaSettings(
        provider=_env_str("MEDIA_PROVIDER", "mock"),
        output_dir=_env_path("MEDIA_OUTPUT_DIR", PROJECT_ROOT / "runtime" / "media"),
        public_base_url=_env_str("MEDIA_PUBLIC_BASE_URL"),
    )

    storage = StorageSettings(
        provider=_env_str("STORAGE_PROVIDER", "local"),
        database_url=_env_str("DATABASE_URL", "") or "",
        mysql_host=_env_str("MYSQL_HOST", "127.0.0.1") or "127.0.0.1",
        mysql_port=_env_int("MYSQL_PORT", 3306),
        mysql_database=_env_str("MYSQL_DATABASE", "video_agent") or "video_agent",
        mysql_user=_env_str("MYSQL_USER", "root") or "root",
        mysql_password=_env_str("MYSQL_PASSWORD"),
    )

    object_storage = ObjectStorageSettings(
        provider=_env_str("OBJECT_STORAGE_PROVIDER", "local"),
        bucket=_env_str("OBJECT_STORAGE_BUCKET", "") or "",
        region=_env_str("OBJECT_STORAGE_REGION", "") or "",
        endpoint=_env_str("OBJECT_STORAGE_ENDPOINT", "") or "",
        access_key_id=_env_str("OBJECT_STORAGE_ACCESS_KEY_ID"),
        access_key_secret=_env_str("OBJECT_STORAGE_ACCESS_KEY_SECRET"),
        prefix=_env_str("OBJECT_STORAGE_PREFIX", "video-agent") or "",
        public_base_url=_env_str("OBJECT_STORAGE_PUBLIC_BASE_URL"),
        use_cname=_env_bool("OBJECT_STORAGE_USE_CNAME", False),
        local_dir=_env_path("OBJECT_STORAGE_LOCAL_DIR", PROJECT_ROOT / "runtime" / "objects"),
    )

    redis = RedisSettings(
        url=_env_str("REDIS_URL", "redis://localhost:6379/0") or "redis://localhost:6379/0",
        enabled=_env_bool("REDIS_ENABLED", False),
    )

    logging_settings = LoggingSettings(
        level=_env_str("LOG_LEVEL", "INFO") or "INFO",
        dir=_env_path("LOG_DIR", PROJECT_ROOT / "runtime" / "logs"),
        to_file=_env_bool("LOG_TO_FILE", True),
        max_bytes=_env_int("LOG_MAX_BYTES", 10 * 1024 * 1024),
        backup_count=_env_int("LOG_BACKUP_COUNT", 5),
    )

    video = VideoGenerationSettings(
        model=_env_str("VIDEO_MODEL", MINI),
        generation_mode=_env_str("VIDEO_GENERATION_MODE", "first_last_frame"),
        resolution=_env_str("VIDEO_RESOLUTION", "480p"),
        ratio=_env_str("VIDEO_RATIO", "16:9"),
        duration=_env_int("VIDEO_DURATION", 5),
        watermark=_env_bool("VIDEO_WATERMARK", False),
        generate_audio=_env_bool("VIDEO_GENERATE_AUDIO", True),
        camera_fixed=_env_bool("VIDEO_CAMERA_FIXED", False),
        max_wait_time=_env_int("VIDEO_MAX_WAIT_TIME", 900),
        poll_interval=_env_int("VIDEO_POLL_INTERVAL", 10),
        return_last_frame=_env_bool("VIDEO_RETURN_LAST_FRAME", True),
        service_tier=_env_str("VIDEO_SERVICE_TIER", "default"),
        callback_url=_env_str("VIDEO_CALLBACK_URL"),
        api_key=_env_str("VOLCENGINE_API_KEY") or _env_str("ARK_API_KEY"),
        base_url=_env_str("VOLCENGINE_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
        or "https://ark.cn-beijing.volces.com/api/v3",
    )

    image = ImageGenerationSettings(
        model=_env_str("IMAGE_MODEL", "doubao-seedream-5-0-260128"),
        size=_env_str("IMAGE_SIZE", "2K"),
        response_format=_env_str("IMAGE_RESPONSE_FORMAT", "url"),
        output_format=_env_str("IMAGE_OUTPUT_FORMAT", "jpeg"),
        optimize_prompt_mode=_env_str("IMAGE_OPTIMIZE_PROMPT_MODE", "standard"),
        watermark=_env_bool("IMAGE_WATERMARK", False),
        reference_count=_env_int("IMAGE_REFERENCE_COUNT", 4),
        reference_frame_mode=_env_str("IMAGE_REFERENCE_FRAME_MODE", "first_last_frame"),
        reference_pair_mode=_env_str("IMAGE_REFERENCE_PAIR_MODE", "sequential_pair"),
        save_remote=_env_bool("IMAGE_SAVE_REMOTE", True),
    )

    workflow = WorkflowSettings(
        max_retries=_env_int("MAX_RETRIES", 3),
        min_quality_score=_env_float("MIN_QUALITY_SCORE", 0.8),
        default_duration=_env_int("DEFAULT_DURATION", _env_int("VIDEO_DURATION", 5)),
        parallel_video_workers=_env_int("PARALLEL_VIDEO_WORKERS", 3),
        wait_human_feedback=_env_bool("WAIT_HUMAN_FEEDBACK", False),
    )

    return AppSettings(
        llm=llm,
        media=media,
        storage=storage,
        object_storage=object_storage,
        redis=redis,
        logging=logging_settings,
        video=video,
        image=image,
        workflow=workflow,
    )
