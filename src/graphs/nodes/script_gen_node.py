"""
剧本生成节点
负责解析用户输入，生成完整的视频剧本
"""
import os
import json
from jinja2 import Template
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk import LLMClient
from langchain_core.messages import HumanMessage, SystemMessage
from graphs.state import ScriptGenInput, ScriptGenOutput


def script_gen_node(state: ScriptGenInput, config: RunnableConfig, runtime: Runtime[Context]) -> ScriptGenOutput:
    """
    title: 剧本生成
    desc: 根据用户需求生成完整的视频剧本，包括故事情节、角色、场景等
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
    user_prompt_content = up_tpl.render({"user_request": state.user_request})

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
        temperature=llm_config.get("temperature", 0.7),
        max_completion_tokens=llm_config.get("max_completion_tokens", 4096),
        thinking=llm_config.get("thinking", "disabled")
    )

    # 提取响应内容
    script_text = ""
    if isinstance(response.content, str):
        script_text = response.content
    elif isinstance(response.content, list):
        if response.content and isinstance(response.content[0], str):
            script_text = " ".join(response.content)
        else:
            text_parts = [item.get("text", "") for item in response.content if isinstance(item, dict) and item.get("type") == "text"]
            script_text = " ".join(text_parts)

    return ScriptGenOutput(script=script_text)
