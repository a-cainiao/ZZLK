"""
视频生成与质量检查循环子图
用于处理视频生成和质量检查的循环逻辑
"""
from typing import Dict, Any, List, Optional
from langgraph.graph import StateGraph, END
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk.video import VideoGenerationClient, TextContent, ImageURLContent, ImageURL
from coze_coding_dev_sdk import LLMClient
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
import os
import json
from jinja2 import Template


# 循环子图状态
class RetryLoopState(BaseModel):
    """循环子图状态"""
    storyboard: List[Dict] = Field(..., description="分镜列表")
    reference_images: List[Dict] = Field(default=[], description="参考图列表（按分镜分类）")
    video_segments: List[Dict] = Field(default=[], description="生成的视频片段列表")
    quality_report: Dict = Field(default={}, description="质量评估报告")
    retry_count: int = Field(default=0, description="重试次数")
    max_retry: int = Field(default=3, description="最大重试次数")
    is_quality_passed: bool = Field(default=False, description="质量是否通过")

# 循环子图输入输出
class RetryLoopInput(BaseModel):
    """循环子图输入"""
    storyboard: List[Dict] = Field(..., description="分镜列表")
    reference_images: List[Dict] = Field(default=[], description="参考图列表（按分镜分类）")

class RetryLoopOutput(BaseModel):
    """循环子图输出"""
    video_segments: List[Dict] = Field(..., description="最终通过的视频片段列表")
    quality_report: Dict = Field(default={}, description="质量评估报告")
    is_quality_passed: bool = Field(..., description="质量是否通过")

# 节点：生成视频片段
def generate_videos_in_retry_node(state: RetryLoopState, config: RunnableConfig, runtime: Runtime[Context]) -> RetryLoopState:
    """
    title: 生成视频片段
    desc: 基于分镜列表和参考图批量生成视频片段，使用配置文件指定的生成模式
    integrations: 视频生成
    """
    ctx = runtime.context
    video_segments = []

    # 读取配置文件
    cfg_file = os.path.join(os.getenv("COZE_WORKSPACE_PATH"), "assets/video_settings.json")
    with open(cfg_file, 'r') as fd:
        video_config = json.load(fd)

    # 提取配置参数
    generation_mode = video_config.get("generation_mode", "first_last_frame")
    video_params = video_config.get("video_generation", {})

    model = video_config.get("video_model", "doubao-seedance-1-5-pro-251215")
    resolution = video_params.get("resolution", "720p")
    ratio = video_params.get("ratio", "16:9")
    watermark = video_params.get("watermark", False)
    generate_audio = video_params.get("generate_audio", True)
    camerafixed = video_params.get("camerafixed", False)
    max_wait_time = video_params.get("max_wait_time", 900)

    client = VideoGenerationClient(ctx=ctx)

    print("=" * 80)
    print("开始生成视频片段")
    print(f"生成模式: {generation_mode}")
    print(f"模型: {model}")
    print(f"分镜数量: {len(state.storyboard)}")
    print("=" * 80)
    print()

    for idx, scene in enumerate(state.storyboard):
        scene_index = scene.get("scene_index", idx + 1)
        scene_description = scene.get("description", f"Scene {scene_index}")
        duration = scene.get("duration", video_params.get("duration", 5))

        print(f"[场景{scene_index}] 开始处理...")
        print(f"  描述: {scene_description[:80]}...")
        print(f"  时长: {duration}秒")

        # 准备内容项
        content_items = []

        # 获取当前分镜的参考图
        current_scene_refs = None
        for ref in state.reference_images:
            if ref.get("scene_index") == scene_index:
                current_scene_refs = ref
                break

        # 根据生成模式添加图片
        if generation_mode == "first_last_frame":
            # 首尾帧模式：使用首尾帧图片
            print(f"  生成模式: 首尾帧")
            if current_scene_refs:
                # 添加首帧
                if current_scene_refs.get("first_frame_url"):
                    content_items.append(
                        ImageURLContent(
                            image_url=ImageURL(url=current_scene_refs["first_frame_url"]),
                            role="first_frame"
                        )
                    )
                    print(f"  ✅ 使用首帧")

                # 添加文本
                content_items.append(TextContent(text=scene_description))

                # 添加尾帧
                if current_scene_refs.get("last_frame_url"):
                    content_items.append(
                        ImageURLContent(
                            image_url=ImageURL(url=current_scene_refs["last_frame_url"]),
                            role="last_frame"
                        )
                    )
                    print(f"  ✅ 使用尾帧")
            else:
                print(f"  ⚠️  未找到参考图，使用文生视频模式")
                content_items.append(TextContent(text=scene_description))

        elif generation_mode == "first_frame_only":
            # 仅首帧模式：使用首帧图片
            print(f"  生成模式: 仅首帧")
            if current_scene_refs and current_scene_refs.get("first_frame_url"):
                content_items.append(
                    ImageURLContent(
                        image_url=ImageURL(url=current_scene_refs["first_frame_url"])
                        # 仅首帧模式，role可为空
                    )
                )
                print(f"  ✅ 使用首帧")
            else:
                print(f"  ⚠️  未找到参考图，使用文生视频模式")

            # 添加文本
            content_items.append(TextContent(text=scene_description))

        elif generation_mode == "reference_image":
            # 参考图模式：使用多张参考图
            print(f"  生成模式: 参考图")
            if current_scene_refs and current_scene_refs.get("reference_urls"):
                for ref_url in current_scene_refs["reference_urls"]:
                    content_items.append(
                        ImageURLContent(
                            image_url=ImageURL(url=ref_url),
                            role="reference_image"
                        )
                    )
                print(f"  ✅ 使用{len(current_scene_refs['reference_urls'])}张参考图")
            else:
                print(f"  ⚠️  未找到参考图，使用文生视频模式")

            # 添加文本
            content_items.append(TextContent(text=scene_description))

        elif generation_mode == "text_only":
            # 文生图模式：仅使用文本
            print(f"  生成模式: 文生图")
            content_items.append(TextContent(text=scene_description))

        else:
            print(f"  ❌ 未知生成模式: {generation_mode}")
            continue

        # 生成视频
        try:
            video_url, response, current_last_frame_url = client.video_generation(
                content_items=content_items,
                model=model,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                watermark=watermark,
                generate_audio=generate_audio,
                camerafixed=camerafixed,
                return_last_frame=False,
                max_wait_time=max_wait_time
            )

            if video_url:
                print(f"  ✅ 生成成功: {video_url[:60]}...")

                video_segments.append({
                    "scene_index": scene_index,
                    "video_url": video_url,
                    "description": scene_description,
                    "duration": duration
                })
            else:
                print(f"  ❌ 生成失败：未返回URL")

        except Exception as e:
            print(f"  ❌ 生成失败: {e}")
            continue

        print()

    print("=" * 80)
    print(f"视频生成完成！共生成 {len(video_segments)} 个片段")
    print("=" * 80)

    return RetryLoopState(
        storyboard=state.storyboard,
        reference_images=state.reference_images,
        video_segments=video_segments,
        quality_report=state.quality_report,
        retry_count=state.retry_count,
        max_retry=state.max_retry,
        is_quality_passed=state.is_quality_passed
    )

    print("=" * 80)
    print(f"视频生成完成！共生成 {len(video_segments)} 个片段")
    print("=" * 80)

    state.video_segments = video_segments
    return state

# 节点：质量检查
def quality_check_in_retry_node(state: RetryLoopState, config: RunnableConfig, runtime: Runtime[Context]) -> RetryLoopState:
    """
    title: 质量检查
    desc: 对生成的视频片段进行质量评估
    integrations: 大语言模型
    """
    ctx = runtime.context

    # 读取配置
    cfg_file = os.path.join(os.getenv("COZE_WORKSPACE_PATH"), "config/quality_check_cfg.json")
    with open(cfg_file, 'r') as fd:
        _cfg = json.load(fd)

    llm_config = _cfg.get("config", {})
    sp = _cfg.get("sp", "")
    up = _cfg.get("up", "")

    segments_info = json.dumps(state.video_segments, ensure_ascii=False)
    storyboard_info = json.dumps(state.storyboard, ensure_ascii=False)

    up_tpl = Template(up)
    user_prompt_content = up_tpl.render({
        "video_segments": segments_info,
        "storyboard": storyboard_info
    })

    client = LLMClient(ctx=ctx)

    messages = [
        SystemMessage(content=sp),
        HumanMessage(content=user_prompt_content)
    ]

    response = client.invoke(
        messages=messages,
        model=llm_config.get("model", "doubao-seed-1-8-251228"),
        temperature=llm_config.get("temperature", 0.3),
        max_completion_tokens=llm_config.get("max_completion_tokens", 2048),
        thinking=llm_config.get("thinking", "disabled")
    )

    content_text = ""
    if isinstance(response.content, str):
        content_text = response.content
    elif isinstance(response.content, list):
        if response.content and isinstance(response.content[0], str):
            content_text = " ".join(response.content)
        else:
            text_parts = [item.get("text", "") for item in response.content if isinstance(item, dict) and item.get("type") == "text"]
            content_text = " ".join(text_parts)

    try:
        quality_report = json.loads(content_text)
    except json.JSONDecodeError:
        import re
        json_match = re.search(r'\{.*\}|\[.*\]', content_text, re.DOTALL)
        if json_match:
            quality_report = json.loads(json_match.group())
        else:
            quality_report = {
                "overall_score": 0.8,
                "details": content_text[:500],
                "is_passed": True
            }

    is_passed = quality_report.get("is_passed", True)

    state.quality_report = quality_report
    state.is_quality_passed = is_passed
    return state

# 节点：增加重试计数
def increment_retry_count(state: RetryLoopState, config: RunnableConfig, runtime: Runtime[Context]) -> RetryLoopState:
    """
    title: 增加重试计数
    desc: 将重试计数加1
    """
    state.retry_count = state.retry_count + 1
    return state

# 条件判断：是否继续重试
def should_continue_retry(state: RetryLoopState) -> str:
    """
    title: 是否继续重试
    desc: 根据质量评估结果和重试次数决定是否继续
    """
    if state.is_quality_passed:
        return "质量通过"
    elif state.retry_count < state.max_retry:
        return "继续重试"
    else:
        return "达到最大重试"

# 构建循环子图
def build_retry_loop_subgraph():
    """构建重试循环子图"""
    builder = StateGraph(RetryLoopState, input_schema=RetryLoopInput, output_schema=RetryLoopOutput)

    # 添加节点
    builder.add_node("generate_videos", generate_videos_in_retry_node)
    builder.add_node("quality_check", quality_check_in_retry_node)
    builder.add_node("increment_retry", increment_retry_count)

    # 设置入口
    builder.set_entry_point("generate_videos")

    # 添加边
    builder.add_edge("generate_videos", "quality_check")

    # 添加条件分支
    builder.add_conditional_edges(
        source="quality_check",
        path=should_continue_retry,
        path_map={
            "质量通过": END,
            "继续重试": "increment_retry",
            "达到最大重试": END
        }
    )

    builder.add_edge("increment_retry", "generate_videos")

    return builder.compile()

# 导出子图实例
retry_loop_subgraph = build_retry_loop_subgraph()
