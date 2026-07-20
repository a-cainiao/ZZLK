"""HTTP contract tests for OSS upload and paginated listing endpoints."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from main import app  # noqa: E402


class FakeObjectStorage:
    oss_enabled = True
    settings = SimpleNamespace(bucket="test-bucket")

    def __init__(self) -> None:
        self.uploaded: bytes | None = None
        self.uploaded_key: str | None = None
        self.list_calls: list[dict[str, object]] = []

    def upload_file(self, source_path: Path, *, key: str) -> str:
        self.uploaded = source_path.read_bytes()
        self.uploaded_key = key
        return f"https://cdn.example.com/video-agent/{key}"

    def qualified_key(self, key: str) -> str:
        return f"video-agent/{key}"

    def list_objects(self, **kwargs: object) -> dict[str, object]:
        self.list_calls.append(kwargs)
        return {
            "bucket": "test-bucket",
            "prefix": "video-agent/manual-tests/",
            "objects": [{"key": "video-agent/manual-tests/a.txt", "size": 3}],
            "count": 1,
            "is_truncated": True,
            "next_continuation_token": "next-page",
        }


class ObjectStorageApiTests(unittest.TestCase):
    def test_upload_endpoint_stores_multipart_file(self) -> None:
        storage = FakeObjectStorage()
        with patch("main.get_object_storage_service", return_value=storage), TestClient(app) as client:
            response = client.post(
                "/storage/objects",
                files={"file": ("todo.txt", b"buy milk", "text/plain")},
                data={"key": "manual-tests/todo.txt"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(storage.uploaded, b"buy milk")
        self.assertEqual(storage.uploaded_key, "manual-tests/todo.txt")
        self.assertEqual(response.json()["key"], "video-agent/manual-tests/todo.txt")

    def test_list_endpoint_forwards_pagination_parameters(self) -> None:
        storage = FakeObjectStorage()
        with patch("main.get_object_storage_service", return_value=storage), TestClient(app) as client:
            response = client.get(
                "/storage/objects",
                params={"prefix": "manual-tests/", "continuation_token": "previous-page", "max_keys": 50},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            storage.list_calls,
            [{"prefix": "manual-tests/", "continuation_token": "previous-page", "max_keys": 50}],
        )
        self.assertEqual(response.json()["next_continuation_token"], "next-page")


if __name__ == "__main__":
    unittest.main()
