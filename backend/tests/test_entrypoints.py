"""Keep project execution on the studio API and LangGraph available from the CLI."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))


class EntrypointTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "PYTHON_DOTENV_DISABLED": "1", "PYTHONUTF8": "1",
            "LLM_PROVIDER": "mock", "MEDIA_PROVIDER": "mock",
            "MEDIA_ALLOW_REAL_IMAGES": "false", "MEDIA_ALLOW_REAL_VIDEO": "false",
            "STORAGE_PROVIDER": "local", "OBJECT_STORAGE_PROVIDER": "local",
            "REDIS_ENABLED": "false", "STUDIO_MEMORY_ONLY": "1",
            "STUDIO_DB": str(Path(folder) / "test.db"),
            "LOG_LEVEL": "ERROR", "LOG_TO_FILE": "false",
        }))

    def test_only_project_scoped_workflow_routes_are_exposed(self):
        from main import app

        retired = {"/run", "/stream_run", "/run_stage", "/stream_run_stage",
                   "/rerun_stage", "/cancel/{run_id}", "/graph_parameter"}
        paths = app.openapi()["paths"]
        self.assertFalse(retired.intersection(paths))
        for action in ("chat", "preview", "run", "pause", "resume"):
            self.assertIn("post", paths["/studio/projects/{project}/" + action])
        self.assertIn("post", paths["/assets/register"])
        with TestClient(app) as client:
            for path in retired:
                with self.subTest(path=path):
                    method = "GET" if path == "/graph_parameter" else "POST"
                    response = client.request(method, path.replace("{run_id}", "test"))
                    self.assertEqual(response.status_code, 404)

    def test_flow_cli_runs_the_langgraph_pipeline_offline(self):
        proc = subprocess.run(
            [sys.executable, str(SRC / "main.py"), "-m", "flow", "-i", "模拟短片"],
            capture_output=True, encoding="utf-8", timeout=60, check=True,
        )
        result = json.loads(proc.stdout)
        self.assertTrue(result["run_id"])
        self.assertEqual(result["stage_status"]["retry_loop"]["status"], "success")
        self.assertTrue(result["quality_report"]["is_passed"])
        self.assertTrue(result["final_video_url"].startswith("mock://"))
        self.assertTrue(result["asset_library"]["url"].startswith("mock://"))
