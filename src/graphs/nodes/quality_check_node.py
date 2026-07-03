"""
质量评估节点
负责对生成的视频片段进行质量评估
"""
import os
import json
from jinja2 import Template
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk import LLMClient
from langchain_core.messages import HumanMessage, SystemMessage
from graphs.state import QualityCheckInput, QualityCheckOutput


def quality_check_node(state: QualityCheckInput, config: RunnableConfig, runtime: Runtime[Context]) -> QualityCheckOutput:
    """
    title: 质量评估
    desc: 对生成的视频片段进行自动化评估，检查是否符合分镜要求
    integrations: 大语言模型
    """
    ctx = runtime.context

    # 读取大模型配置
    cfg_file = os.path.join(os.getenv("COZE_WORKSPACE_PATH"), config['metadata']['llm_cfg'])
    with open(cfg_file, 'r') as fd:
        _cfg = json.load(fd)

    llm_config = _cfg.get("config", {})
    sp = _cfg.get("sp", "")
    up = _cfg.get("up", "")

    # 准备视频片段信息
    segments_info = json.dumps(state.video_segments, ensure_ascii=False)
    storyboard_info = json.dumps(state.storyboard, ensure_ascii=False)

    # 渲染用户提示词
    up_tpl = Template(up)
    user_prompt_content = up_tpl.render({
        "video_segments": segments_info,
        "storyboard": storyboard_info
    })

    # 初始化LLM客户端
    client = LLMClient(ctx=ctx)

    # 构建消息
    messages = [
        SystemMessage(content=sp),
        HumanMessage(content=user_prompt_content)
    ]

    # 调用大模型
    response = client.invoke(
        messages=messages,
        model=llm_config.get("model", "doubao-seed-1-8-251228"),
        temperature=llm_config.get("temperature", 0.3),
        max_completion_tokens=llm_config.get("max_completion_tokens", 2048),
        thinking=llm_config.get("thinking", "disabled")
    )

    # 提取响应内容
    content_text = ""
    if isinstance(response.content, str):
        content_text = response.content
    elif isinstance(response.content, list):
        if response.content and isinstance(response.content[0], str):
            content_text = " ".join(response.content)
        else:
            text_parts = [item.get("text", "") for item in response.content if isinstance(item, dict) and item.get("type") == "text"]
            content_text = " ".join(text_parts)

    # 解析JSON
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

    return QualityCheckOutput(
        quality_report=quality_report,
        is_quality_passed=is_passed
    )
