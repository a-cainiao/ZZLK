# 映作开发指南

映作默认打开自由画布。改动前先按下面的入口确定影响范围，再从 [SKILLS.md](SKILLS.md) 选读任务相关的项目技能。安装和用户操作见 [README](README.md)，画布交互、数据模型和扩展约定见[自由画布设计方案](docs/映作自由画布设计方案.md)。

## 先确定改动属于哪条流程

| 入口 | 负责的工作 | 主要代码 |
| --- | --- | --- |
| `/canvas/:project?` | 空白创作、自由连线、选区提案、分支、单卡生成和剪辑草稿 | [画布前端](frontend/src/features/canvas/)、[画布 API](backend/src/api/canvas.py)、[单卡调度](backend/src/harness/canvas.py) |
| `/studio` | 正式制作、逐镜调试、费用、审片、剪辑与交付 | [工作台前端](frontend/src/features/studio/)、[导演规划](backend/src/agents/director.py)、[14 步依赖](backend/src/graphs/studio.py)、[执行器](backend/src/harness/studio.py) |
| LangGraph CLI | 独立运行主图及质检重试子图 | [主图](backend/src/graphs/graph.py)、[阶段注册](backend/src/graphs/stages.py)、[重试子图](backend/src/graphs/loop_graph_retry.py) |

- [前端路由](frontend/src/App.tsx)将首次访问引到 `/canvas`。新项目从空白画布开始，已有项目恢复保存的内容与视野。两个页面沿用同一项目 ID 和素材，分别保存画布与正式制作版本。
- 自由画布按实际连线取输入，同一个工具可以反复使用。新增普通画布工具无需改 Studio 步骤或 LangGraph 主图。只有 LangGraph 节点采用 `state -> dict` 约定。
- 画布提案只创建可审阅的草案。应用提案、连线、复制、选版本和整理布局都不触发生成。正式组片与单镜替换通过[画布剪辑接口逻辑](backend/src/harness/canvas_edit.py)预览影响，确认后复用[工作台写入逻辑](backend/src/harness/clip_edits.py)。画布撤销只影响草稿。

## 画布数据与执行

- [文档与布局](backend/src/services/canvas_store.py)分别使用 `revision`、`layout_revision`。保存时核对两者，拖动、折叠和视野变化只写布局。发生 409 时保留未提交内容，避免覆盖另一窗口的修改。
- 文字输入跟随编辑，媒体连线固定 `asset_id`。首次得到结果可补齐空引用，重拍或切换版本后由用户选择更新哪些引用。保留旧产物、剪辑引用和历史下载能力。
- 从[工具清单](backend/src/services/canvas_tools.py)声明工具版本、端口、参数、依赖和执行方式。服务端验证连线及参数。专用编辑器在[前端注册表](frontend/src/features/canvas/toolEditors.tsx)按需加载。工程包只能携带数据，不能指定执行代码、模型服务地址或密钥。缺失工具版本的已有卡片保留只读能力。
- 画布单卡执行走保存、预览、确认、提交和历史查询。沿用订单校验、`request_id` 去重、项目租约和费用账本。状态不明时先核对原任务与回执，避免重复下单或擅自切换到云端。

## 开发环境与约束

- 后端使用 Python 3.12、FastAPI、Pydantic 和 LangGraph。前端使用 React、TypeScript、Vite、React Flow、TanStack Query、React Router 和 Tailwind CSS，通用组件在 [components/ui](frontend/src/components/ui/)。
- 前后端通过 HTTP 通信。开发时 [Vite](frontend/vite.config.ts) 将浏览器的 `/api/studio/…` 转发到 FastAPI 的 `/studio/…`，默认后端为 `http://127.0.0.1:5000`。保留本机会话和来源校验。
- 模型、媒体和存储供应商通过 [services](backend/src/services/) 适配，业务节点不绑定平台 SDK 或 runtime。LLM 提示词放在 [backend/prompts](backend/prompts/) 的 Markdown 文件中，沿用二级标题分段和 Jinja 占位符。
- 保持 Windows 本地开发和 Linux 部署兼容。使用已激活的 conda 环境或项目虚拟环境，路径相对项目定位。勿提交 `.env`、密钥、令牌、原片或 `runtime/` 运行数据。配置项变动同步更新 [.env.example](.env.example)。
- 从仓库根目录运行 `python scripts/studio_dev.py`，使用打印的地址，端口占用时会顺延。默认保持模拟模型和本地存储。支持本机媒体处理需按工具准备 FFmpeg 和 FFprobe。
- `--comfy` 仅启用后端所在机器的 ComfyUI。`--configured` 读取环境配置，可能访问外部服务。独立 CLI 不经过 Studio 的付费确认。测试优先使用隔离环境，真实生成按用户授权的模型、素材和用量执行。

## 按改动范围验证

在仓库根目录运行相关命令。浏览器测试使用 Playwright Chromium 和独立模拟服务。

```sh
python scripts/studio_dev.py --check
python -m unittest discover -s backend/tests -p "test_canvas*.py"
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm --prefix frontend run test:studio -- canvas.spec.ts canvas-groups.spec.ts
```

改动正式制作或供应商适配时，从[技能索引](SKILLS.md)选择对应测试。功能入口、执行边界或工具协议变化时同步更新相关文档。区分已通过、跳过和需要真实设备验证的项目。
