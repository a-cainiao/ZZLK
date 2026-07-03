"""
分镜规划节点
负责将剧本拆解为结构化的分镜列表
"""
import os
import json
from jinja2 import Template
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk import LLMClient
from langchain_core.messages import HumanMessage, SystemMessage
from graphs.state import StoryboardInput, StoryboardOutput


def storyboard_node(state: StoryboardInput, config: RunnableConfig, runtime: Runtime[Context]) -> StoryboardOutput:
    """
    title: 分镜规划
    desc: 将剧本拆解为分镜列表，包含镜头号、景别、画面描述、运镜、时长、对白等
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

    # 渲染用户提示词
    up_tpl = Template(up)
    user_prompt_content = up_tpl.render({"script": state.script})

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
        temperature=llm_config.get("temperature", 0.5),
        max_completion_tokens=llm_config.get("max_completion_tokens", 4096),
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
        storyboard = json.loads(content_text)
    except json.JSONDecodeError:
        # 如果解析失败，尝试提取JSON部分
        import re
        json_match = re.search(r'\{.*\}|\[.*\]', content_text, re.DOTALL)
        if json_match:
            storyboard = json.loads(json_match.group())
        else:
            # 创建默认分镜
            storyboard = [
                {
                    "scene_index": 1,
                    "description": content_text[:200],
                    "duration": 5,
                    "shot_type": "远景",
                    "camera_movement": "静止"
                }
            ]

    return StoryboardOutput(storyboard=storyboard)
