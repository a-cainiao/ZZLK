# 映作后端

在仓库根目录运行以下命令。依赖安装见[快速开始](../README.md#快速开始)。

| 入口 | 适用场景 | 状态与执行 |
| --- | --- | --- |
| [工作台 API](src/api/studio.py) `/studio` | 导演对话、14 步画布、素材卡、逐镜调试 | 通过项目 ID 和版本号读写 SQLite，真实媒体需要逐次确认 |
| [LangGraph 命令行](#langgraph-命令行) `-m flow` | 用 Python 脚本或命令行运行完整主图和质检重试子图 | 接受文字或 JSON 输入，按环境配置运行，可将快照写入 MySQL |

## 启动和检查

本机开发推荐 `python scripts/studio_dev.py`。脚本默认用模拟模型和本地存储，同时启动前后端。界面密钥管理需要使用脚本打印的前端地址。后端地址可以直接访问 `/health`、`/docs` 和 `/studio`。

只需后端时，可在 PowerShell 的新终端使用以下配置，避免加载已有 `.env` 中的模型和存储设置。

```powershell
$env:PYTHON_DOTENV_DISABLED = "1"
$env:LLM_PROVIDER = "mock"
$env:MEDIA_PROVIDER = "mock"
$env:STORAGE_PROVIDER = "local"
$env:OBJECT_STORAGE_PROVIDER = "local"
$env:REDIS_ENABLED = "false"
python -m uvicorn main:app --app-dir backend/src --host 127.0.0.1 --port 5000
```

前端通过 Vite 将 `/api/studio` 转发到后端的 `/studio`。分开启动、Linux 环境和本机设置的差异见[分别启动前后端](../docs/导演工作台.md#分别启动前后端)。工作台请使用单进程后端。

## 工作台 API

先用 `GET /studio` 获取步骤、项目和可用能力。用 `POST /studio/project-design` 预览创作参数，`POST /studio/projects` 创建项目。用 `GET /studio/projects/{project}` 读取设置、当前版本、产物和运行状态。下表路径均相对于该项目地址。

| 方法与路径 | 用途 |
| --- | --- |
| `POST /chat`、`POST /preview` | 让导演规划，或直接预览指定步骤、镜头和预估用量 |
| `POST /run`、`POST /pause` | 执行计划或请求在步骤之间暂停 |
| `POST /resume-preview`、`POST /resume` | 预览剩余步骤，或直接继续无需确认的任务 |
| `GET /trace/{revision}`、`GET /versions/{version}` | 查看步骤记录或项目快照 |
| `POST /restore/{version}` | 恢复到指定版本 |

写入时使用最新的 `revision`。遇到 HTTP 409 先刷新项目，再核对变更。恢复付费任务时，先用最新版本请求 `/resume-preview`。用户确认后，将返回的 `plan` 提交到项目的 `/run`，并在 `X-Studio-Confirm` 请求头中携带新的 `confirmation`。接口约束见[执行和存储](../docs/导演工作台.md#执行和存储)，请求类型可参考[工作台客户端](../frontend/src/features/studio/client.ts)。

## 用脚本调试分镜

按上面的[启动和检查](#启动和检查)单独启动模拟后端，再在另一个终端运行以下 Python 示例。将 `base` 中的端口改为实际**后端**端口。示例会新建一个项目，按顺序执行从主题策划到分镜设计的五步，只使用本地模板。若当前服务已通过工作台保存模型设置，直接请求执行接口可能返回 HTTP 403。此时可使用画布调试，或另开一个模拟服务运行示例。

```python
import time
import requests

base = "http://127.0.0.1:5000/studio/projects"


def post(url, data):
    response = requests.post(url, json=data, timeout=10)
    response.raise_for_status()
    return response.json()


project = post(base, {
    "title": "分镜调试",
    "settings": {"user_request": "一片茶叶的清晨", "duration_seconds": 15,
                 "scene_count": 3, "ratio": "16:9", "audio_mode": "music"},
})
url = f"{base}/{project['id']}"
preview = post(url + "/preview", {
    "revision": project["revision"],
    "settings": project["settings"],
    "nodes": ["brief", "outline_gen", "story_gen", "key_elements", "storyboard"],
    "use_llm": False, "real_images": False, "real_video": False,
})
if preview["errors"] or preview["images"] or preview["videos"]:
    raise RuntimeError(preview["errors"] or "请检查执行范围")

state = post(url + "/run", preview["plan"])
deadline = time.monotonic() + 30
while state["run"]["status"] == "running":
    if time.monotonic() >= deadline:
        raise TimeoutError(f"查询超时，可继续查看 {url}")
    time.sleep(0.2)
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    state = response.json()

if state["run"]["status"] != "success":
    raise RuntimeError(state["run"]["detail"])
for shot in state["outputs"]["storyboard"]:
    print(shot["scene_index"], shot["duration"], shot["description"])
```

在已有项目上调试时，先读取最新项目，提交它的 `revision` 和 `settings`。单步用 `nodes: ["storyboard"]`，限定镜头可加 `scene_indexes: [2]`。上游结果必须有效，首次分镜设计会创建全片清单。需要全部步骤时，按 `GET /studio` 返回的 `steps` 取出所有 `id` 作为 `nodes`。

### 迁移旧脚本

以下 7 个根路径已下线。旧脚本需要先创建或读取项目，使用工作台的计划格式提交请求。新版路径中的 `{project}` 是项目 ID。

| 已下线的入口 | 当前用法 |
| --- | --- |
| `/run`、`/run_stage`、`/rerun_stage` | 在 `/studio/projects/{project}/preview` 指定步骤和镜头，再把返回的 `plan` 提交到 `/studio/projects/{project}/run` |
| `/stream_run`、`/stream_run_stage` | 轮询 `GET /studio/projects/{project}` 的 `run.status`，从项目的 `trace` 查看步骤记录 |
| `/cancel/{run_id}` | 用 `POST /studio/projects/{project}/pause` 请求在步骤之间暂停，已提交的供应商任务仍可能计费 |
| `/graph_parameter` | 工作台步骤见 `GET /studio`，HTTP 请求结构见 `/docs`。独立图的输入输出见 [GraphInput 与 GraphOutput](src/graphs/state.py) |

## LangGraph 命令行

[主图](src/graphs/graph.py)从初始化开始，依次生成大纲、剧本与要素、分镜和参考图，调用[视频生成与质检重试子图](src/graphs/loop_graph_retry.py)，再整合视频、归档素材。工作台的 14 步调度由[执行器](src/harness/studio.py)负责，两者共用部分生产节点和服务适配器。

**独立命令行直接读取环境配置，不经过工作台的模型开关、费用预览或逐次确认。** 下面的 PowerShell 示例禁用 `.env` 加载并启用模拟模式。模拟结果中的 `mock://` 仅为工件标识。

```powershell
$env:PYTHON_DOTENV_DISABLED = "1"
$env:LLM_PROVIDER = "mock"
$env:MEDIA_PROVIDER = "mock"
$env:STORAGE_PROVIDER = "local"
$env:OBJECT_STORAGE_PROVIDER = "local"
$env:REDIS_ENABLED = "false"
python backend/src/main.py -m flow -i "制作一支城市宣传片"
```

`-i` 也接受符合 [GraphInput](src/graphs/state.py) 的 JSON 对象。Python 代码可在 `backend/src` 导入路径下调用 `graphs.graph.main_graph.invoke(...)` 或 `ainvoke(...)`。直接调用图时由调用方保存结果。命令行使用 `STORAGE_PROVIDER=mysql` 时会尝试写入[运行快照](src/services/storage.py)。

## 其他 HTTP 接口

- `GET /health` 返回后端状态和已启用的 MySQL、Redis 连通性检查结果。
- `POST /assets/register` 接收服务端目录或清单路径 `asset_library_path`，也可直接传入 `uploaded_assets`。注册的素材独立于工作台项目。要建立工作台素材卡，请使用[项目素材库](../docs/导演工作台.md#角色定妆场景与素材画布)。
- `POST /storage/objects` 和 `GET /storage/objects` 用于 [OSS 上传和分页查询](../docs/oss接口文档.md)。

## 环境配置

上面的模拟启动命令会在当前终端禁用 `.env` 加载。切换到环境配置时，请打开新终端，按需将 [.env.example](../.env.example) 中的变量写入仓库根目录的私有 `.env`。模板包含 MySQL、OSS 和 Redis 的示例值。仅使用本机存储时，设置 `STORAGE_PROVIDER=local`、`OBJECT_STORAGE_PROVIDER=local` 和 `REDIS_ENABLED=false`。不要提交密钥或把密钥写入项目、提示词和请求示例。

| 功能 | 配置 |
| --- | --- |
| 文本 | 设置 `LLM_PROVIDER`、`LLM_MODEL` 和对应供应商密钥。工作台环境模式另需 `STUDIO_ENABLE_LLM=true` |
| 图片和视频 | 方舟适配器使用 `MEDIA_PROVIDER=volcengine` 和 `VOLCENGINE_API_KEY`。通过 `MEDIA_ALLOW_REAL_IMAGES`、`MEDIA_ALLOW_REAL_VIDEO` 分别授权，`MEDIA_MAX_REAL_IMAGES`、`MEDIA_MAX_REAL_VIDEOS` 控制单次上限 |
| 工作台环境模式 | 使用 `python scripts/studio_dev.py --configured` 启动。真实媒体还需 `STUDIO_ENABLE_REAL_MEDIA=true`，详见[素材与费用](../docs/导演工作台.md#素材与费用) |
| 视频输入 | `VIDEO_GENERATION_MODE` 可设为 `first_frame_only`、`first_last_frame`、`reference_image` 或 `text_only`。工作台另有[逐镜规格](../docs/导演工作台.md#视频规格与费用) |
| 阿里云 OSS | 配置 `OBJECT_STORAGE_PROVIDER=oss`、Bucket、地域、访问凭据和对象前缀。可选 Endpoint 与公开访问地址。上传和分页查询示例见 [OSS 接口](../docs/oss接口文档.md) |

## 开发与验证

[提示词](prompts/)使用 Markdown 二级标题分段，支持 Jinja 占位符。外部模型与媒体服务统一放在 [src/services](src/services/)。在模拟环境中运行 `python backend/tests/smoke_test.py` 验证 LangGraph 主图和重试子图，完整命令见[测试指南](../docs/导演工作台.md#验证)。
