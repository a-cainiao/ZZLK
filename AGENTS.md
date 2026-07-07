# AGENTS.md

## 项目概述

- 名称: 视频生产多 Agent 协作工作流
- 技术栈: Python 3.12, LangGraph, FastAPI, Pydantic；前端使用 React, TypeScript, Vite, Tailwind CSS, shadcn/ui, TanStack Query, Zustand, React Router
- 运行方式: Windows/conda 本地开发，Linux 部署
- 外部依赖策略: 不依赖平台绑定 runtime/SDK。LLM 和媒体生成通过 `backend/src/services` 适配层接入。
- 目录策略: `backend/` 放后端，`frontend/` 放前端，前后端只通过 HTTP API 通信。
- 前端开发: 默认通过 Vite `/api` 代理访问后端 `http://127.0.0.1:5000`，shadcn 组件源码放在 `frontend/src/components/ui`

## 当前节点

| 节点名 | 文件 | 功能 |
| --- | --- | --- |
| init | `backend/src/graphs/graph.py` | 初始化工作流配置 |
| outline_gen | `backend/src/graphs/nodes/outline_gen_node.py` | 生成视频/故事大纲 |
| story_gen | `backend/src/graphs/nodes/story_gen_node.py` | 基于大纲生成完整故事/视频内容，并提取关键角色/场景/物体 |
| storyboard | `backend/src/graphs/nodes/storyboard_node.py` | 生成结构化分镜脚本 |
| generate_ref_images | `backend/src/graphs/nodes/generate_ref_images_node.py` | 生成每个分镜的参考图工件 |
| retry_loop | `backend/src/graphs/loop_graph_retry.py` | 生成视频片段并质检重试 |
| video_integration | `backend/src/graphs/nodes/video_integration_node.py` | 整合最终视频工件 |
| asset_management | `backend/src/graphs/nodes/asset_management_node.py` | 输出素材库 manifest |

## 提示词

- 提示词统一存放在 `backend/prompts/*.md`
- LLM 节点优先读取 Markdown 提示词，不在代码里硬编码大段提示词
- 提示词文件使用 `## System`、`## User` 或自定义二级标题分段
- 提示词支持 Jinja 占位符，例如 `{{ user_request }}`

## 工作流

```text
user_request
  -> outline_gen
  -> story_gen
  -> storyboard
  -> generate_ref_images
  -> retry_loop_subgraph
  -> video_integration
  -> asset_management
```

## 配置

- `.env`: 统一配置文件，本地和部署均使用，不提交仓库
- `.env.example`: 可提交的配置模板

示例:

```env
LLM_PROVIDER=openai
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
MEDIA_PROVIDER=mock
```

## 开发原则

- 节点函数保持纯 LangGraph 风格: `state -> dict`
- 业务节点不直接依赖具体供应商 SDK
- 供应商接入放在 `backend/src/services`
- 默认 mock 后端必须可在 Windows conda 环境完整跑通
- 不在仓库中保存 API Key、对象存储凭据或平台 token
## 部署说明
--后续会使用Linux部署，目前先在Windows本地开发，注意做好兼容性处理
