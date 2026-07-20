"""Object storage adapter for workflow artifacts.

The workflow keeps provider-specific SDK usage in this module. Local and mock
development therefore do not require the Alibaba Cloud SDK or credentials.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote, urlparse

from loguru import logger

from settings import ObjectStorageSettings, get_settings


class ObjectStorageService:
    """Publish generated files to the configured object storage provider."""

    def __init__(self, settings: ObjectStorageSettings | None = None) -> None:
        self.settings = settings or get_settings().object_storage
        self._oss_client = None

    @property
    def oss_enabled(self) -> bool:
        return self.settings.provider == "oss"

    def upload_file(self, source_path: Path, *, key: str) -> str:
        """Upload *source_path* and return the URL used by downstream nodes."""
        source_path = source_path.resolve()
        if not source_path.is_file():
            raise FileNotFoundError(f"Object storage source file does not exist: {source_path}")

        if not self.oss_enabled:
            return source_path.as_uri()

        object_key = self._object_key(key)
        result = self._client().put_object_from_file(
            self._put_object_request(object_key),
            str(source_path),
        )
        logger.info(
            "OSS upload complete bucket={} key={} status={} request_id={}",
            self.settings.bucket,
            object_key,
            getattr(result, "status_code", "unknown"),
            getattr(result, "request_id", "unknown"),
        )
        return self._public_url(object_key)

    def qualified_key(self, key: str) -> str:
        """Return the complete OSS key, including the configured prefix."""
        return self._object_key(key)

    def list_objects(
        self,
        *,
        prefix: str = "",
        continuation_token: str | None = None,
        max_keys: int = 100,
    ) -> dict[str, object]:
        """List one page of objects with OSS ListObjectsV2 pagination."""
        if not self.oss_enabled:
            raise RuntimeError("OBJECT_STORAGE_PROVIDER must be oss to list OSS objects")
        self._validate_oss_settings()
        if not 1 <= max_keys <= 1000:
            raise ValueError("max_keys must be between 1 and 1000")

        try:
            import alibabacloud_oss_v2 as oss
        except ImportError as exc:  # pragma: no cover - deployment dependency
            raise RuntimeError("OBJECT_STORAGE_PROVIDER=oss requires alibabacloud-oss-v2") from exc

        result = self._client().list_objects_v2(
            oss.ListObjectsV2Request(
                bucket=self.settings.bucket,
                prefix=self._list_prefix(prefix),
                continuation_token=continuation_token or None,
                max_keys=max_keys,
            )
        )
        objects = []
        for item in result.contents or []:
            key = str(getattr(item, "key", ""))
            last_modified = getattr(item, "last_modified", None)
            objects.append(
                {
                    "key": key,
                    "url": self._public_url(key),
                    "size": getattr(item, "size", None),
                    "etag": getattr(item, "etag", None),
                    "last_modified": last_modified.isoformat() if last_modified else None,
                    "storage_class": getattr(item, "storage_class", None),
                }
            )
        return {
            "bucket": self.settings.bucket,
            "prefix": getattr(result, "prefix", self._list_prefix(prefix)),
            "objects": objects,
            "count": len(objects),
            "is_truncated": bool(getattr(result, "is_truncated", False)),
            "next_continuation_token": getattr(result, "next_continuation_token", None),
        }

    def _client(self):
        if self._oss_client is not None:
            return self._oss_client

        self._validate_oss_settings()
        try:
            import alibabacloud_oss_v2 as oss
        except ImportError as exc:  # pragma: no cover - deployment dependency
            raise RuntimeError(
                "OBJECT_STORAGE_PROVIDER=oss requires alibabacloud-oss-v2; "
                "run `python -m pip install -r requirements.txt`."
            ) from exc

        config = oss.config.load_default()
        config.region = self.settings.region
        config.credentials_provider = oss.credentials.StaticCredentialsProvider(
            self.settings.access_key_id,
            self.settings.access_key_secret,
        )
        if self.settings.endpoint:
            config.endpoint = self.settings.endpoint
        if self.settings.use_cname:
            config.use_cname = True
        self._oss_client = oss.Client(config)
        return self._oss_client

    def _put_object_request(self, key: str):
        # Kept separate so this module stays importable without the optional SDK.
        import alibabacloud_oss_v2 as oss

        return oss.PutObjectRequest(bucket=self.settings.bucket, key=key)

    def _validate_oss_settings(self) -> None:
        missing = [
            name
            for name, value in {
                "OBJECT_STORAGE_BUCKET": self.settings.bucket,
                "OBJECT_STORAGE_REGION": self.settings.region,
                "OBJECT_STORAGE_ACCESS_KEY_ID": self.settings.access_key_id,
                "OBJECT_STORAGE_ACCESS_KEY_SECRET": self.settings.access_key_secret,
            }.items()
            if not value
        ]
        if missing:
            raise RuntimeError("OBJECT_STORAGE_PROVIDER=oss requires " + ", ".join(missing))

    def _object_key(self, key: str) -> str:
        clean_key = key.replace("\\", "/").lstrip("/")
        if not clean_key or clean_key.startswith("../") or "/../" in clean_key:
            raise ValueError(f"Invalid object storage key: {key!r}")
        prefix = self.settings.prefix.strip("/")
        return f"{prefix}/{clean_key}" if prefix else clean_key

    def _list_prefix(self, prefix: str) -> str:
        clean_prefix = prefix.replace("\\", "/").lstrip("/")
        if clean_prefix.startswith("../") or "/../" in clean_prefix:
            raise ValueError(f"Invalid object storage prefix: {prefix!r}")
        configured_prefix = self.settings.prefix.strip("/")
        if not configured_prefix:
            return clean_prefix
        return f"{configured_prefix}/{clean_prefix}" if clean_prefix else f"{configured_prefix}/"

    def _public_url(self, key: str) -> str:
        encoded_key = quote(key, safe="/-_.~")
        if self.settings.public_base_url:
            return f"{self.settings.public_base_url.rstrip('/')}/{encoded_key}"

        endpoint = self.settings.endpoint.strip()
        if endpoint:
            endpoint_with_scheme = endpoint if "://" in endpoint else f"https://{endpoint}"
            parsed = urlparse(endpoint_with_scheme)
            if not parsed.netloc:
                raise ValueError(f"Invalid OBJECT_STORAGE_ENDPOINT: {self.settings.endpoint!r}")
            if self.settings.use_cname:
                return f"{parsed.scheme}://{parsed.netloc}/{encoded_key}"
            return f"{parsed.scheme}://{self.settings.bucket}.{parsed.netloc}/{encoded_key}"

        return f"https://{self.settings.bucket}.oss-{self.settings.region}.aliyuncs.com/{encoded_key}"


def get_object_storage_service() -> ObjectStorageService:
    return ObjectStorageService()
