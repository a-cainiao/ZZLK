# 项目能力说明

当前项目不再使用平台绑定 skill/runtime。能力通过 `backend/src/services` 中的适配层提供：

- `services.llm`: `mock` 或 OpenAI-compatible LLM
- `services.media`: 本地 mock 媒体后端

本地开发默认使用 mock，可完整跑通 LangGraph 工作流；Linux 部署时通过 `.env` 切换真实 LLM。

后续接入真实图片/视频/剪辑供应商时，优先扩展 `backend/src/services/media.py`，保持节点和图结构稳定。
