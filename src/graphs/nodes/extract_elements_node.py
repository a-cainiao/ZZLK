"""
关键元素提取节点
从剧本中提取关键角色和场景
"""
import os
import json
from jinja2 import Template
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk import LLMClient
from langchain_core.messages import HumanMessage, SystemMessage
from graphs.state import ExtractElementsInput, ExtractElementsOutput


def extract_elements_node(state: ExtractElementsInput, config: RunnableConfig, runtime: Runtime[Context]) -> ExtractElementsOutput:
    """
    title: 关键元素提取
    desc: 从剧本中提取关键角色和场景，为后续参考图生成提供依据
    integrations: 大语言模型
    """
    ctx = runtime.context

    # 读取配置
    cfg_file = os.path.join(os.getenv("COZE_WORKSPACE_PATH"), "config/extract_elements_cfg.json")
    with open(cfg_file, 'r') as fd:
        _cfg = json.load(fd)

    llm_config = _cfg.get("config", {})
    sp = _cfg.get("sp", "")
    up = _cfg.get("up", "")

    # 渲染提示词
    up_tpl = Template(up)
    user_prompt_content = up_tpl.render({"script": state.script})

    # 初始化LLM
    client = LLMClient(ctx=ctx)

    messages = [
        SystemMessage(content=sp),
        HumanMessage(content=user_prompt_content)
    ]

    response = client.invoke(
        messages=messages,
        model=llm_config.get("model", "doubao-seed-1-8-251228"),
        temperature=llm_config.get("temperature", 0.5),
        max_completion_tokens=llm_config.get("max_completion_tokens", 2048),
        thinking=llm_config.get("thinking", "disabled")
    )

    # 提取内容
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
        key_elements = json.loads(content_text)
    except json.JSONDecodeError:
        import re
        json_match = re.search(r'\{.*\}|\[.*\]', content_text, re.DOTALL)
        if json_match:
            key_elements = json.loads(json_match.group())
        else:
            key_elements = []

    return ExtractElementsOutput(key_elements=key_elements)
