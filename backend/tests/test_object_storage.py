"""Unit checks for the Alibaba Cloud OSS adapter."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from services.object_storage import ObjectStorageService  # noqa: E402
from settings import ObjectStorageSettings  # noqa: E402


class ObjectStorageServiceTests(unittest.TestCase):
    def _settings(self, **changes: object) -> ObjectStorageSettings:
        values: dict[str, object] = {
            "provider": "oss",
            "bucket": "media-bucket",
            "region": "cn-hangzhou",
            "endpoint": "https://oss-cn-hangzhou.aliyuncs.com",
            "access_key_id": "test-id",
            "access_key_secret": "test-secret",
            "prefix": "video-agent",
        }
        values.update(changes)
        return ObjectStorageSettings(**values)

    def test_upload_uses_oss_v2_and_returns_public_url(self) -> None:
        calls: list[object] = []
        config = SimpleNamespace()
        client = SimpleNamespace(
            put_object_from_file=lambda request, path: calls.append((request, path))
            or SimpleNamespace(status_code=200, request_id="request-1")
        )
        fake_oss = SimpleNamespace(
            config=SimpleNamespace(load_default=lambda: config),
            credentials=SimpleNamespace(
                StaticCredentialsProvider=lambda key_id, key_secret: (key_id, key_secret)
            ),
            Client=lambda received_config: client,
            PutObjectRequest=lambda **kwargs: SimpleNamespace(**kwargs),
        )

        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            sys.modules, {"alibabacloud_oss_v2": fake_oss}
        ):
            source = Path(temp_dir) / "首帧 image.png"
            source.write_bytes(b"image")
            url = ObjectStorageService(self._settings()).upload_file(
                source,
                key="media/reference_images/首帧 image.png",
            )

        self.assertEqual(config.region, "cn-hangzhou")
        self.assertEqual(config.endpoint, "https://oss-cn-hangzhou.aliyuncs.com")
        self.assertEqual(config.credentials_provider, ("test-id", "test-secret"))
        request, uploaded_path = calls[0]
        self.assertEqual(request.bucket, "media-bucket")
        self.assertEqual(request.key, "video-agent/media/reference_images/首帧 image.png")
        self.assertTrue(str(uploaded_path).endswith("首帧 image.png"))
        self.assertEqual(
            url,
            "https://media-bucket.oss-cn-hangzhou.aliyuncs.com/"
            "video-agent/media/reference_images/%E9%A6%96%E5%B8%A7%20image.png",
        )

    def test_public_base_url_and_cname_are_respected(self) -> None:
        service = ObjectStorageService(
            self._settings(
                endpoint="https://assets.example.com",
                public_base_url="https://cdn.example.com/media/",
                use_cname=True,
            )
        )

        self.assertEqual(
            service._public_url("video-agent/final videos/final.mp4"),
            "https://cdn.example.com/media/video-agent/final%20videos/final.mp4",
        )

    def test_missing_oss_configuration_fails_before_sdk_import(self) -> None:
        service = ObjectStorageService(self._settings(access_key_secret=None))

        with self.assertRaisesRegex(RuntimeError, "OBJECT_STORAGE_ACCESS_KEY_SECRET"):
            service._validate_oss_settings()

    def test_list_objects_uses_v2_pagination_and_returns_metadata(self) -> None:
        config = SimpleNamespace()
        requests: list[object] = []
        result = SimpleNamespace(
            prefix="video-agent/manual-tests/",
            contents=[
                SimpleNamespace(
                    key="video-agent/manual-tests/todo.txt",
                    size=327,
                    etag='"etag"',
                    last_modified=None,
                    storage_class="Standard",
                )
            ],
            is_truncated=True,
            next_continuation_token="next-token",
        )
        client = SimpleNamespace(list_objects_v2=lambda request: requests.append(request) or result)
        fake_oss = SimpleNamespace(
            config=SimpleNamespace(load_default=lambda: config),
            credentials=SimpleNamespace(StaticCredentialsProvider=lambda *_: None),
            Client=lambda _: client,
            ListObjectsV2Request=lambda **kwargs: SimpleNamespace(**kwargs),
        )

        with patch.dict(sys.modules, {"alibabacloud_oss_v2": fake_oss}):
            page = ObjectStorageService(self._settings()).list_objects(
                prefix="manual-tests/",
                continuation_token="previous-token",
                max_keys=50,
            )

        self.assertEqual(requests[0].prefix, "video-agent/manual-tests/")
        self.assertEqual(requests[0].continuation_token, "previous-token")
        self.assertEqual(requests[0].max_keys, 50)
        self.assertEqual(page["objects"][0]["key"], "video-agent/manual-tests/todo.txt")
        self.assertEqual(page["next_continuation_token"], "next-token")


if __name__ == "__main__":
    unittest.main()
