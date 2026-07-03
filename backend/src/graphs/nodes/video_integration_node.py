"""Final video integration node."""
from __future__ import annotations

from graphs.nodes.common import model_dump_list
from graphs.state import GlobalState
from services.media import get_media_service


def video_integration_node(state: GlobalState) -> dict:
    if not state.video_segments:
        raise RuntimeError("没有可用的视频片段，无法整合最终视频")
    final_video_url = get_media_service().integrate_video(
        video_segments=model_dump_list(state.video_segments),
        storyboard=model_dump_list(state.storyboard),
    )
    return {"final_video_url": final_video_url}
