"""
视频片段生成子图
用于循环处理单个分镜的视频生成
"""
from typing import Dict, Any
from langgraph.graph import StateGraph, END
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk.video import VideoGenerationClient, TextContent
from pydantic import BaseModel, Field

# 子图状态
class LoopState(BaseModel):
    """子图状态"""
    scene_index: int = Field(..., description="场景索引")
    scene_description: str = Field(..., description="场景描述")
    duration: int = Field(default=5, description="视频时长")
    video_url: str = Field(default="", description="生成的视频URL")

# 子图输入输出
class LoopInput(BaseModel):
    """子图输入"""
    scene_index: int = Field(..., description="场景索引")
    scene_description: str = Field(..., description="场景描述")
    duration: int = Field(default=5, description="视频时长")

class LoopOutput(BaseModel):
    """子图输出"""
    video_url: str = Field(..., description="生成的视频URL")
    scene_index: int = Field(..., description="场景索引")

# 节点：生成单个视频片段
def generate_segment_node(state: LoopState, config: RunnableConfig, runtime: Runtime[Context]) -> LoopOutput:
    """
    title: 生成视频片段
    desc: 基于场景描述生成单个视频片段
    integrations: 视频生成
    """
    ctx = runtime.context

    # 初始化视频生成客户端
    client = VideoGenerationClient(ctx=ctx)

    # 生成视频
    video_url, response, _ = client.video_generation(
        content_items=[
            TextContent(text=state.scene_description)
        ],
        model="doubao-seedance-1-5-pro-251215",
        resolution="720p",
        ratio="16:9",
        duration=state.duration,
        watermark=False
    )

    return LoopOutput(
        video_url=video_url if video_url else "",
        scene_index=state.scene_index
    )

# 编译子图
def build_video_segment_subgraph():
    """构建视频片段生成子图"""
    builder = StateGraph(LoopState, input_schema=LoopInput, output_schema=LoopOutput)

    # 添加节点
    builder.add_node("generate_segment", generate_segment_node)

    # 设置入口
    builder.set_entry_point("generate_segment")

    # 添加边
    builder.add_edge("generate_segment", END)

    return builder.compile()

# 导出子图实例
video_segment_subgraph = build_video_segment_subgraph()
