"""Local-only workbench model profiles. Never export secrets into projects or os.environ."""
from __future__ import annotations

import json
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import RLock
from typing import Literal
from uuid import uuid4

import requests
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from services.llm_providers.studio_http import StudioHTTPProvider
from services.shot_design import MAX_IMAGES_PER_RUN, MAX_SHOTS
from services.seedance import MINI, Resolution, VideoDefaults, validate_spec
from services.video_cost import video_catalog
from services.studio_usage import token_usage
from services.studio_vault import StudioVault, default_vault_path
from settings import BACKEND_ROOT, PROJECT_ROOT, ImageGenerationSettings, LLMSettings, get_settings, _llm_default_model

Provider = Literal["volcengine", "openai", "dashscope", "kimi"]
Source = Literal["environment", "local"]
# Local UI cannot redirect an existing key to an arbitrary URL. Custom gateways
# remain available in separately managed, environment-configured installations.
PROVIDERS = {
    "volcengine": ("火山方舟", "https://ark.cn-beijing.volces.com/api/v3", ("VOLCENGINE_API_KEY", "ARK_API_KEY")),
    "openai": ("OpenAI", "https://api.openai.com/v1", ("OPENAI_API_KEY",)),
    "dashscope": ("阿里云百炼", "https://dashscope.aliyuncs.com/compatible-mode/v1", ("DASHSCOPE_API_KEY",)),
    "kimi": ("Kimi", "https://api.moonshot.cn/v1", ("KIMI_API_KEY",)),
}
_MODEL = r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,159}$"


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text_provider: Provider = "volcengine"
    text_model: str = Field(default=_llm_default_model("volcengine"), pattern=_MODEL)
    image_model: str = Field(default=ImageGenerationSettings().model, pattern=_MODEL)
    video_model: str = Field(default=MINI, pattern=_MODEL)
    video_resolution: Resolution = "480p"
    video_budget_fen: int | None = Field(default=None, ge=1, le=100_000_000, strict=True)
    sources: dict[Provider, Source] = Field(default_factory=dict)
    text_enabled: bool = False
    image_limit: int = Field(default=0, ge=0, le=MAX_IMAGES_PER_RUN, strict=True)
    video_limit: int = Field(default=0, ge=0, le=MAX_SHOTS, strict=True)

    @model_validator(mode="after")
    def supported_video(self):
        validate_spec(self.video_model, self.video_resolution)
        return self

    def video_defaults(self):
        return VideoDefaults(self.video_model, self.video_resolution, self.video_budget_fen)


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str
    preferences: Preferences
    keys: dict[Provider, SecretStr] = Field(default_factory=dict, repr=False)
    remove: list[Provider] = Field(default_factory=list)


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    source: Source
    key: SecretStr | None = Field(default=None, repr=False)


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    confirm: Literal["one-text-request"]


@dataclass(frozen=True, repr=False)
class ActiveModels:
    text: LLMSettings | None
    media_key: str | None
    preferences: Preferences
    revision: str

    def limits(self) -> dict[str, int]:
        return {"images": self.preferences.image_limit, "videos": self.preferences.video_limit}


def _project_values() -> dict:
    # Read-only. Do not interpolate values or load them into the global environment.
    if os.getenv("STUDIO_MEMORY_ONLY") == "1":
        return {}
    result = {}
    for path in (BACKEND_ROOT / ".env", PROJECT_ROOT / ".env"):
        if path.is_file():
            result.update(dotenv_values(path, interpolate=False, encoding="utf-8-sig"))
    return {**result, **os.environ}


def _existing(provider: str, values: dict):
    _, endpoint, names = PROVIDERS[provider]
    configured = (values.get(provider.upper() + "_BASE_URL") or endpoint).strip().rstrip("/")
    if configured != endpoint:
        return None
    return next((values[name].strip() for name in names if values.get(name)), None)


def _credential(value: str | None) -> str:
    if not value:
        raise ValueError("当前来源没有可用的密钥，请先添加密钥或切换来源。")
    value = value.strip()
    if not re.fullmatch(r"[!-~]{6,4096}", value):
        raise ValueError("密钥格式无效，请只粘贴密钥本身，去掉空格和换行。")
    return value


def _probe(provider: Provider, key: str) -> dict:
    """Only GET /models. Never follow redirects, expose upstream errors or submit a completion."""
    _, base, _ = PROVIDERS[provider]
    try:
        with requests.get(base + "/models", headers={"Authorization": "Bearer " + key},
                          timeout=(5, 12), allow_redirects=False, stream=True) as response:
            if response.status_code in (401, 403):
                raise ValueError("鉴权未通过，请检查密钥、所属区域及查询模型列表的权限。")
            if response.status_code == 429:
                raise ValueError("供应商暂时限制了请求频率，请稍后再试。")
            if response.status_code != 200:
                raise ValueError(f"模型列表查询失败（HTTP {response.status_code}），请核对供应商和权限。")
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > 4 * 1024 * 1024:
                    raise ValueError("模型列表响应过大，已停止读取。")
            try:
                parsed = json.loads(data)
            except (ValueError, UnicodeError):
                parsed = None
            if not isinstance(parsed, dict) or not isinstance(parsed.get("data"), list):
                raise ValueError("未收到可识别的模型列表，请检查供应商配置。")
            ids = {item["id"] for item in parsed["data"] if isinstance(item, dict)
                   and isinstance(item.get("id"), str) and re.fullmatch(_MODEL, item["id"])
                   and key not in item["id"]}
            return dict(count=len(ids), models=sorted(ids)[:1000])
    except requests.RequestException:
        raise ValueError("暂时无法连接供应商，请检查网络、代理和所在区域。") from None


class ModelRack:
    def __init__(self, vault: StudioVault):
        self.vault = vault
        self.lock = RLock()
        self.revision = uuid4().hex
        if os.environ.get("STUDIO_SHARED_SIGNING_KEY"):
            if os.environ.get("STUDIO_LOCAL_SESSION"):
                raise ValueError("多进程模式请使用环境配置，不能同时开启本机密钥管理")
            self.revision = os.getenv("STUDIO_CONFIG_REVISION", "shared-v1")
        self.active: ActiveModels | None = None
        self.sampling = False
        self.in_use = 0

    @contextmanager
    def operation(self, revision: str):
        """Pin credentials during planning or dispatch, including across an async boundary."""
        with self.lock:
            if revision and revision != self.revision:
                from services.studio_store import Conflict
                raise Conflict("模型设置已更新，请核对当前模型并重新预览。")
            self.in_use += 1
        try:
            yield
        finally:
            with self.lock:
                self.in_use -= 1

    def status(self):
        with self.lock:
            document = self.vault.read()
            values = _project_values()
            keys = document.get("keys", {})
            prefs = self.active.preferences.model_copy(deep=True) if self.active else Preferences.model_validate(
                document.get("preferences", {}))
            providers = {}
            for name, (label, endpoint, _) in PROVIDERS.items():
                existing = bool(_existing(name, values))
                prefs.sources.setdefault(name, "local" if name in keys or not existing else "environment")
                providers[name] = dict(label=label, endpoint=endpoint, local=name in keys, environment=existing,
                                       default_model=_llm_default_model(name))
            return dict(revision=self.revision, persistent=self.vault.path is not None, providers=providers,
                          preferences=prefs.model_dump(), max_image_limit=MAX_IMAGES_PER_RUN,
                        max_video_limit=MAX_SHOTS, video=video_catalog(prefs.video_defaults()))

    def video_defaults(self) -> VideoDefaults:
        with self.lock:
            if self.active:
                return self.active.preferences.video_defaults()
            if os.getenv("STUDIO_ENABLE_REAL_MEDIA", "").lower() in {"1", "true"}:
                video = get_settings().video
                return VideoDefaults(video.model, video.resolution)
            # Saved local choices also apply to mock previews after a restart.
            # Never reactivate permission to spend from a saved profile.
            if os.getenv("STUDIO_LOCAL_SESSION"):
                return Preferences.model_validate(self.vault.read().get("preferences", {})).video_defaults()
            return VideoDefaults()

    def probe(self, request: Probe):
        with self.lock:
            if request.source == "environment":
                key = _existing(request.provider, _project_values())
            elif request.key is not None:
                key = request.key.get_secret_value()
            else:
                key = self.vault.read().get("keys", {}).get(request.provider)
        return _probe(request.provider, _credential(key))

    def sample(self, request: Sample):
        """A single, capped provider request, independent of the project and agent loop."""
        from graphs.nodes.common import load_prompt
        with self.lock:
            if request.revision != self.revision or not self.active or not self.active.text:
                raise ValueError("请先开启并保存当前文本模型。")
            if self.sampling:
                raise ValueError("试发请求正在进行中，请勿重复发送。")
            text = self.active.text
            self.sampling = True
        try:
            prompt = load_prompt("studio_connection").user
            started = time.monotonic()
            result = StudioHTTPProvider(text).invoke(
                system_prompt="", user_prompt=prompt, purpose="studio_connection"
            )
            return dict(elapsed_ms=round((time.monotonic()-started)*1000), success=True,
                        usage=token_usage(result.usage))
        finally:
            with self.lock:
                self.sampling = False

    def save(self, update: Update):
        with self.lock:
            if self.sampling:
                raise ValueError("文本测试正在进行，请稍后再保存设置。")
            if self.in_use:
                raise ValueError("导演正在使用当前模型配置，请稍后再保存设置。")
            if update.revision != self.revision:
                raise ValueError("模型设置已在其他页面更新，请重新打开设置。")
            keys = dict(self.vault.read().get("keys", {}))
            for provider in update.remove:
                if provider in update.keys:
                    raise ValueError("不能同时移除并更新同一密钥。")
                keys.pop(provider, None)
            for provider, key in update.keys.items():
                keys[provider] = _credential(key.get_secret_value())
            values = _project_values()
            prefs = update.preferences.model_copy(deep=True)
            for value in (prefs.text_model, prefs.image_model, prefs.video_model):
                if (value.startswith(("sk-", "Bearer")) or value in keys.values() or
                        any(value == _existing(name, values) for name in PROVIDERS)):
                    raise ValueError("模型 ID 输入框不能填写密钥。")

            def chosen(name):
                if prefs.sources.get(name, "local") == "environment":
                    return _credential(_existing(name, values))
                return _credential(keys.get(name))

            text = None
            if prefs.text_enabled:
                provider = prefs.text_provider
                text = LLMSettings(provider=provider, api_key=chosen(provider), model=prefs.text_model,
                                   base_url=PROVIDERS[provider][1])
            media_key = chosen("volcengine") if prefs.image_limit or prefs.video_limit else None
            # Persist choices, never the permission to spend. The next server starts offline.
            stored = prefs.model_dump(exclude={"text_enabled", "image_limit", "video_limit"})
            self.vault.write({"keys": keys, "preferences": stored})
            self.revision = uuid4().hex
            self.active = ActiveModels(text, media_key, prefs, self.revision)
            return self.status()


rack = ModelRack(StudioVault(default_vault_path()))
_text_profile: ContextVar[LLMSettings | None] = ContextVar("studio_text_profile", default=None)


@contextmanager
def text_profile(use_llm: bool):
    active = rack.active
    if use_llm and active and not active.text:
        raise ValueError("真实文本模型已关闭，请重新选择模型。")
    token = _text_profile.set(active.text if use_llm and active else None)
    try:
        yield
    finally:
        _text_profile.reset(token)


def current_text() -> LLMSettings | None:
    return _text_profile.get()


# Includes one possible format repair and, for storyboards, a separate critique.
_TEXT_REQUESTS = {"brief": 2, "outline_gen": 2, "story_gen": 2, "key_elements": 1, "storyboard": 4}


def max_text_requests(plan, scopes: dict) -> int | None:
    if not plan.use_llm:
        return 0
    if not rack.active:
        return None  # Environment-managed SDKs may have their own retry policy.
    return sum(_TEXT_REQUESTS.get(step, 0) for step in scopes)


def execution_models(plan, scopes: dict) -> dict[str, str]:
    """Only list provider/model labels for scheduled external steps, never credentials."""
    profile = rack.active
    result = {}
    for step in scopes:
        if plan.use_llm and step in _TEXT_REQUESTS:
            if profile and profile.text:
                result[step] = PROVIDERS[profile.text.provider][0] + " · " + profile.text.model
            else:
                result[step] = "服务端文本模型"
        if plan.real_images and step == "generate_ref_images":
            result[step] = "火山方舟 · " + (profile.preferences.image_model if profile else "服务端图片模型")
    return result
