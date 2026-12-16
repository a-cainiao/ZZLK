"""Final video integration node."""
from __future__ import annotations

from graphs.nodes.common import model_dump_list
from graphs.state import GlobalState
from services.media import get_media_service
from services.media_policy import selected_scene_indexes
from settings import get_settings


def video_integration_node(state: GlobalState) -> dict:
    if not state.video_segments:
        raise RuntimeError("没有可用的视频片段，无法整合最终视频")
    report = state.quality_report
    if (
        not report.is_passed
        or report.failed_scene_indexes
        or report.overall_score < get_settings().workflow.min_quality_score
    ):
        raise RuntimeError("视频质检未通过，已停止整合")
    expected = selected_scene_indexes([scene.scene_index for scene in state.storyboard], [])
    segments = {item.scene_index: item for item in state.video_segments if item.video_url}
    if set(segments) != expected or len(state.video_segments) != len(expected):
        raise RuntimeError("视频片段与完整分镜不匹配，已停止整合")
    final_video_url = get_media_service().integrate_video(
        video_segments=model_dump_list([segments[scene.scene_index] for scene in state.storyboard]),
        storyboard=model_dump_list(state.storyboard),
    )
    return {"final_video_url": final_video_url}
