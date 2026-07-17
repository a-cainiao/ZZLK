"""Smoke test for the backend LangGraph workflow."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

# This script must never consume a real LLM or media-generation quota, even
# when the developer's local .env contains production provider settings.
os.environ["LLM_PROVIDER"] = "mock"
os.environ["MEDIA_PROVIDER"] = "mock"

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

from graphs.graph import main_graph  # noqa: E402
from graphs.stages import WORKFLOW_STAGE_ORDER  # noqa: E402
from services.json_utils import to_plain_data  # noqa: E402


def main() -> None:
    result = to_plain_data(main_graph.invoke({"user_request": "制作一个关于城市夜景的宣传视频"}))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    assert result["final_video_url"]
    assert result["quality_report"]["is_passed"] is True
    assert result["asset_library"]["url"]
    assert result["stage_status"]["init"]["status"] == "success"
    for stage in WORKFLOW_STAGE_ORDER:
        assert result["stage_status"][stage]["status"] == "success"


if __name__ == "__main__":
    main()
