"""Asset library loading, keywording, and scene matching."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from loguru import logger
from graphs.state import AssetItem, AssetMatch
from settings import PROJECT_ROOT


MEDIA_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".mp4",
    ".mov",
    ".avi",
    ".mp3",
    ".wav",
    ".aac",
}

ASSET_TYPE_HINTS = {
    "主角": "role",
    "角色": "role",
    "配角": "supporting_role",
    "场景": "scene",
    "固定场景": "scene",
    "物体": "object",
    "素材": "object",
    "风格": "style",
    "audio": "audio",
    "voice": "audio",
    "video": "video",
    "role": "role",
    "scene": "scene",
    "object": "object",
    "style": "style",
}


def build_keywords(*texts: str) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()
    for text in texts:
        if not text:
            continue
        normalized = re.sub(r"[_\-./\\]+", " ", text.lower())
        tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]+", normalized)
        for token in tokens:
            if token not in seen:
                seen.add(token)
                keywords.append(token)
    return keywords


def _stable_asset_id(path: str, name: str) -> str:
    raw = f"{path}|{name}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:16]


def _as_project_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _path_url(path: Path) -> str:
    try:
        return path.resolve().as_uri()
    except ValueError:
        return ""


def _guess_type(path: Path, raw: dict[str, Any] | None = None) -> str:
    explicit = (raw or {}).get("type")
    if explicit:
        return str(explicit)
    for part in reversed(path.parts):
        lower = part.lower()
        for hint, asset_type in ASSET_TYPE_HINTS.items():
            if hint.lower() in lower:
                return asset_type
    suffix = path.suffix.lower()
    if suffix in {".mp3", ".wav", ".aac"}:
        return "audio"
    if suffix in {".mp4", ".mov", ".avi"}:
        return "video"
    return "other"


def _asset_from_raw(raw: dict[str, Any], base_dir: Path | None = None) -> AssetItem:
    raw_path = str(raw.get("path") or "")
    path = _as_project_path(raw_path) if raw_path else None
    if path and base_dir and not Path(raw_path).is_absolute():
        path = base_dir / raw_path
    name = str(raw.get("name") or (path.stem if path else raw.get("asset_id") or "asset"))
    description = str(raw.get("description") or "")
    keywords = list(raw.get("keywords") or [])
    keywords.extend(build_keywords(name, description, " ".join(raw.get("tags") or [])))
    path_str = str(path.resolve()) if path else raw_path
    url = str(raw.get("url") or (_path_url(path) if path and path.exists() else ""))
    return AssetItem(
        asset_id=str(raw.get("asset_id") or _stable_asset_id(path_str, name)),
        name=name,
        type=_guess_type(path or Path(name), raw),
        path=path_str,
        url=url,
        description=description,
        keywords=list(dict.fromkeys(keywords)),
        tags=list(raw.get("tags") or []),
        fixed=bool(raw.get("fixed", False)),
        metadata=dict(raw.get("metadata") or {}),
    )


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fd:
        return json.load(fd)


class AssetLibraryService:
    def load_assets(self, *, library_path: str = "", uploaded_assets: list[AssetItem] | None = None) -> list[AssetItem]:
        assets: list[AssetItem] = []
        if library_path:
            path = _as_project_path(library_path)
            if path.exists() and path.is_file():
                assets.extend(self._load_manifest(path))
            elif path.exists() and path.is_dir():
                assets.extend(self._scan_directory(path))
            else:
                logger.warning("素材库路径不存在 path={}", path)

        assets.extend(uploaded_assets or [])
        deduped = self._dedupe_assets(assets)
        logger.info(
            "素材加载完成 has_library_path={} uploaded_assets={} resolved_assets={}",
            bool(library_path),
            len(uploaded_assets or []),
            len(deduped),
        )
        return deduped

    def _load_manifest(self, path: Path) -> list[AssetItem]:
        raw = _load_json(path)
        if isinstance(raw, dict):
            raw_items = raw.get("assets", [])
        else:
            raw_items = raw
        if not isinstance(raw_items, list):
            return []
        return [_asset_from_raw(item, path.parent) for item in raw_items if isinstance(item, dict)]

    def _scan_directory(self, directory: Path) -> list[AssetItem]:
        assets: list[AssetItem] = []
        for path in directory.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
                continue
            sidecar = path.with_suffix(".json")
            raw: dict[str, Any] = {}
            if sidecar.exists():
                try:
                    loaded = _load_json(sidecar)
                    raw = loaded if isinstance(loaded, dict) else {}
                except json.JSONDecodeError:
                    raw = {}
            raw.setdefault("path", str(path))
            raw.setdefault("name", path.stem)
            assets.append(_asset_from_raw(raw, directory))
        return assets

    def _dedupe_assets(self, assets: list[AssetItem]) -> list[AssetItem]:
        result: list[AssetItem] = []
        seen: set[str] = set()
        for asset in assets:
            key = asset.asset_id or asset.path or asset.url or asset.name
            if key in seen:
                continue
            seen.add(key)
            result.append(asset)
        return result

    def match_assets(self, *, scene_text: str, assets: list[AssetItem], limit: int = 6) -> list[AssetMatch]:
        scene_keywords = set(build_keywords(scene_text))
        matches: list[AssetMatch] = []
        for asset in assets:
            asset_keywords = set(asset.keywords or build_keywords(asset.name, asset.description, " ".join(asset.tags)))
            overlap = sorted(scene_keywords & asset_keywords)
            fixed_bonus = 0.5 if asset.fixed and asset.type in {"role", "scene", "object", "style"} else 0.0
            score = float(len(overlap)) + fixed_bonus
            if score <= 0:
                continue
            matches.append(
                AssetMatch(
                    asset_id=asset.asset_id,
                    name=asset.name,
                    type=asset.type,
                    url=asset.url,
                    path=asset.path,
                    score=score,
                    matched_keywords=overlap,
                )
            )
        return sorted(matches, key=lambda item: item.score, reverse=True)[:limit]


def get_asset_library_service() -> AssetLibraryService:
    return AssetLibraryService()
