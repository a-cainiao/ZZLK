"""
视频整合节点
负责将通过质量检查的视频片段进行剪辑、添加转场、音效、字幕，合成最终视频
"""
import os
import json
from typing import List, Dict
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk.video_edit import VideoEditClient, SubtitleConfig, FontPosConfig, TextItem
from coze_coding_dev_sdk import TTSClient
from graphs.state import VideoIntegrationInput, VideoIntegrationOutput


def video_integration_node(state: VideoIntegrationInput, config: RunnableConfig, runtime: Runtime[Context]) -> VideoIntegrationOutput:
    """
    title: 视频整合
    desc: 将视频片段按顺序剪辑、添加转场、音效和字幕，合成最终视频
    integrations: 视频编辑, 音频
    """
    ctx = runtime.context

    # 初始化视频编辑客户端
    edit_client = VideoEditClient(ctx=ctx)

    # 提取视频URL列表
    video_urls = [seg.get("video_url", "") for seg in state.video_segments if seg.get("video_url")]

    if not video_urls:
        raise Exception("没有可用的视频片段")

    # 合并视频（添加转场效果）
    # 选择转场效果ID：圆形打开、百叶窗
    transitions = ["1182376", "1182356"]

    concat_response = edit_client.concat_videos(
        videos=video_urls,
        transitions=transitions[:min(len(video_urls) - 1, len(transitions))]
    )

    merged_video_url = concat_response.url

    # 生成并添加字幕
    subtitle_config = SubtitleConfig(
        font_pos_config=FontPosConfig(
            pos_x="0",
            pos_y="90%",
            width="100%",
            height="10%"
        ),
        font_size=36,
        font_color="#FFFFFFFF",
        font_type="1525745",
        background_color="#00000000",
        background_border_width=0,
        border_width=1,
        border_color="#00000088"
    )

    # 从分镜列表生成字幕
    text_list = []
    current_time = 0.0

    for idx, scene in enumerate(state.storyboard):
        if idx >= len(state.video_segments):
            break

        duration = state.video_segments[idx].get("duration", scene.get("duration", 5))
        description = scene.get("description", f"Scene {idx + 1}")

        text_item = TextItem(
            start_time=current_time,
            end_time=current_time + duration,
            text=description[:100]  # 限制字幕长度
        )
        text_list.append(text_item)
        current_time += duration

    # 添加字幕
    if text_list:
        subtitle_response = edit_client.add_subtitles(
            video=merged_video_url,
            subtitle_config=subtitle_config,
            text_list=text_list
        )
        final_video_url = subtitle_response.url
    else:
        final_video_url = merged_video_url

    return VideoIntegrationOutput(final_video_url=final_video_url)
