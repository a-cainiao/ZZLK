"""
视频批量生成节点
负责基于分镜批量生成视频片段
"""
import os
from typing import List, Dict
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk.video import VideoGenerationClient, TextContent
from graphs.state import VideoBatchGenInput, VideoBatchGenOutput
from graphs.loop_graph import video_segment_subgraph


def video_batch_gen_node(state: VideoBatchGenInput, config: RunnableConfig, runtime: Runtime[Context]) -> VideoBatchGenOutput:
    """
    title: 视频素材生成
    desc: 基于分镜列表批量生成视频片段
    integrations: 视频生成
    """
    ctx = runtime.context

    # 调用子图循环生成视频片段
    video_segments = []

    for idx, scene in enumerate(state.storyboard):
        scene_index = scene.get("scene_index", idx + 1)
        scene_description = scene.get("description", f"Scene {scene_index}")
        duration = scene.get("duration", 5)

        # 准备子图输入
        subgraph_input = {
            "scene_index": scene_index,
            "scene_description": scene_description,
            "duration": duration
        }

        # 调用子图
        subgraph_result = video_segment_subgraph.invoke(subgraph_input)

        # 收集结果
        if subgraph_result.get("video_url"):
            video_segments.append({
                "scene_index": scene_index,
                "video_url": subgraph_result.get("video_url"),
                "description": scene_description
            })

    return VideoBatchGenOutput(video_segments=video_segments)
