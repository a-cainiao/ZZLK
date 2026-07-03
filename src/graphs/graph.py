"""
视频生产工作流主图编排
实现从用户需求到最终视频的完整流程
"""
from langgraph.graph import StateGraph, END
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from graphs.state import (
    GlobalState,
    GraphInput,
    GraphOutput,
    RetryLoopCallInput,
    RetryLoopCallOutput
)

# 导入节点函数
from graphs.nodes.script_gen_node import script_gen_node
from graphs.nodes.extract_elements_node import extract_elements_node
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.storyboard_node import storyboard_node
from graphs.nodes.video_integration_node import video_integration_node
from graphs.nodes.asset_management_node import asset_management_node
from graphs.loop_graph_retry import retry_loop_subgraph

def call_retry_loop_node(state: RetryLoopCallInput, config: RunnableConfig, runtime: Runtime[Context]) -> RetryLoopCallOutput:
    """
    title: 视频生成与质量检查循环
    desc: 调用子图循环生成视频并进行质量检查
    integrations: 视频生成, 大语言模型
    """
    # 准备子图输入
    subgraph_input = {
        "storyboard": state.storyboard,
        "reference_images": state.reference_images
    }

    # 调用子图
    subgraph_result = retry_loop_subgraph.invoke(subgraph_input)

    # 返回结果
    return RetryLoopCallOutput(
        video_segments=subgraph_result.get("video_segments", []),
        quality_report=subgraph_result.get("quality_report", {}),
        is_quality_passed=subgraph_result.get("is_quality_passed", False)
    )

# 创建主图
builder = StateGraph(GlobalState, input_schema=GraphInput, output_schema=GraphOutput)

# 添加节点
builder.add_node("script_gen", script_gen_node, metadata={"type": "agent", "llm_cfg": "config/script_gen_cfg.json"})
builder.add_node("extract_elements", extract_elements_node, metadata={"type": "agent", "llm_cfg": "config/extract_elements_cfg.json"})
builder.add_node("generate_ref_images", generate_ref_images_node, metadata={"type": "task"})
builder.add_node("storyboard", storyboard_node, metadata={"type": "agent", "llm_cfg": "config/storyboard_cfg.json"})
builder.add_node("retry_loop", call_retry_loop_node, metadata={"type": "loopcond"})
builder.add_node("video_integration", video_integration_node, metadata={"type": "task"})
builder.add_node("asset_management", asset_management_node, metadata={"type": "task"})

# 设置入口点
builder.set_entry_point("script_gen")

# 添加后续边
builder.add_edge("script_gen", "extract_elements")
builder.add_edge("extract_elements", "storyboard")
builder.add_edge("storyboard", "generate_ref_images")
builder.add_edge("generate_ref_images", "retry_loop")
builder.add_edge("retry_loop", "video_integration")
builder.add_edge("video_integration", "asset_management")
builder.add_edge("asset_management", END)

# 编译主图
main_graph = builder.compile()
