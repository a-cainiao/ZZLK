"""Unit tests for optional MySQL workflow persistence."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

import services.storage as storage  # noqa: E402


class FakeCursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple | None]] = []
        self.executed_many: list[tuple[str, list[tuple]]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None

    def execute(self, statement: str, values: tuple | None = None) -> None:
        self.executed.append((statement, values))

    def executemany(self, statement: str, values: list[tuple]) -> None:
        self.executed_many.append((statement, values))


class FakeConnection:
    def __init__(self) -> None:
        self.cursor_instance = FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return self.cursor_instance


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = SimpleNamespace(
            llm=SimpleNamespace(provider="mock", model="mock-model"),
            media=SimpleNamespace(provider="mock"),
            storage=SimpleNamespace(mysql_database="video_agent"),
        )

    def test_ensure_schema_executes_project_schema(self) -> None:
        connection = FakeConnection()
        with patch.object(storage, "mysql_storage_enabled", return_value=True), patch.object(
            storage,
            "get_mysql_server_connection",
            return_value=connection,
        ), patch.object(storage, "_schema_statements", return_value=["CREATE TABLE example (id INT)"]), patch.object(
            storage,
            "get_settings",
            return_value=self.settings,
        ):
            self.assertTrue(storage.ensure_mysql_schema())

        self.assertEqual(connection.cursor_instance.executed[0][0], "CREATE TABLE example (id INT)")

    def test_persist_snapshot_writes_run_status_and_artifacts(self) -> None:
        connection = FakeConnection()
        request_payload = {
            "user_request": "制作一条短视频",
            "production_plan": {"video_ratio": "9:16"},
            "uploaded_assets": [
                {
                    "asset_id": "role-zhang",
                    "name": "张叔",
                    "type": "role",
                    "fixed": True,
                }
            ],
        }
        result_payload = {
            "final_video_url": "https://example.com/final.mp4",
            "quality_report": {"is_passed": True},
            "stage_status": {"storyboard": {"status": "success", "message": "ok"}},
            "reference_images": [
                {
                    "scene_index": 1,
                    "first_frame_url": "https://example.com/first.png",
                    "last_frame_url": "https://example.com/last.png",
                }
            ],
            "video_segments": [{"scene_index": 1, "video_url": "https://example.com/segment.mp4"}],
            "human_feedback": [{"stage": "generate_ref_images", "instruction": "保持张叔形象"}],
        }
        with patch.object(storage, "mysql_storage_enabled", return_value=True), patch.object(
            storage,
            "ensure_mysql_schema",
            return_value=True,
        ), patch.object(storage, "get_mysql_connection", return_value=connection), patch.object(
            storage,
            "get_settings",
            return_value=self.settings,
        ):
            self.assertTrue(
                storage.persist_workflow_snapshot(
                    run_id="run-1",
                    status="success",
                    request_payload=request_payload,
                    result_payload=result_payload,
                )
            )

        statements = "\n".join(statement for statement, _ in connection.cursor_instance.executed)
        self.assertIn("INSERT INTO workflow_runs", statements)
        self.assertIn("DELETE FROM workflow_artifacts", statements)
        self.assertIn("DELETE FROM workflow_human_feedback", statements)
        batch_statements = "\n".join(statement for statement, _ in connection.cursor_instance.executed_many)
        self.assertIn("workflow_stage_status", batch_statements)
        self.assertIn("asset_items", batch_statements)
        self.assertIn("workflow_artifacts", batch_statements)
        self.assertIn("workflow_human_feedback", batch_statements)

    def test_persist_asset_items_upserts_registered_assets(self) -> None:
        connection = FakeConnection()
        with patch.object(storage, "mysql_storage_enabled", return_value=True), patch.object(
            storage,
            "ensure_mysql_schema",
            return_value=True,
        ), patch.object(storage, "get_mysql_connection", return_value=connection):
            self.assertTrue(storage.persist_asset_items([{"asset_id": "style-1", "name": "电影感", "type": "style"}]))

        self.assertEqual(len(connection.cursor_instance.executed_many), 1)
        self.assertIn("asset_items", connection.cursor_instance.executed_many[0][0])


if __name__ == "__main__":
    unittest.main()
