"""Asset library node."""
from __future__ import annotations

from graphs.nodes.common import model_dump_list
from graphs.state import GlobalState
from services.media import get_media_service


def asset_management_node(state: GlobalState) -> dict:
    payload = {
        "user_request": state.user_request,
        "production_plan": state.production_plan.model_dump(),
        "common_video_requirements": state.common_video_requirements,
        "asset_library_path": state.asset_library_path,
        "uploaded_assets": model_dump_list(state.uploaded_assets),
        "available_assets": model_dump_list(state.available_assets),
        "human_feedback": model_dump_list(state.human_feedback),
        "outline": state.outline,
        "story": state.story,
        "key_elements": model_dump_list(state.key_elements),
        "storyboard": model_dump_list(state.storyboard),
        "reference_images": model_dump_list(state.reference_images),
        "video_segments": model_dump_list(state.video_segments),
        "quality_report": state.quality_report.model_dump(),
        "final_video_url": state.final_video_url,
        "stage_status": {
            key: value.model_dump() if hasattr(value, "model_dump") else value
            for key, value in state.stage_status.items()
        },
    }
    asset_library = get_media_service().save_asset_library(payload=payload)
    return {"asset_library": asset_library}
