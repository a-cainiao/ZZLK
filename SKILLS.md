# 项目能力说明

当前项目不依赖平台绑定 runtime。LLM、图片、视频能力通过 `backend/src/services` 中的适配层接入：

- `services.llm`: `mock` 或 OpenAI-compatible LLM
- `services.media`: 本地 mock 媒体后端或 Volcengine HTTP adapter

本地开发默认使用 mock，可完整跑通 LangGraph 工作流；Linux 部署时通过 `.env` 切换真实供应商。

## 项目内 Skills

- `skills/seedream-image-workflow`: 只覆盖 Seedream 生图链路，用于参考图 prompt、多参考图输入、首尾帧组图、本地落图和 metadata 复盘。
- `skills/seedance-i2v-workflow`: 覆盖 Seedance 图生视频链路，用于视频 prompt、content roles、首尾帧视频入参、轮询和重试。

后续接入真实图片/视频/剪辑供应商时，优先扩展 `backend/src/services/media.py`，保持节点和图结构稳定。
