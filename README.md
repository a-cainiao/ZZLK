# Video Agent Workflow

前后端分离结构：

- `backend/`: LangGraph + FastAPI 后端
- `frontend/`: 前端预留目录
- `.env.example`: 统一配置模板

配置只从环境变量读取。复制 `.env.example` 为 `.env` 后按需修改：

```powershell
Copy-Item .env.example .env
```

## 后端环境

```powershell
conda activate zzlk
python --version  # 3.12.11
python -m pip install -r requirements.txt
```

## 本地运行

默认 `LLM_PROVIDER=mock`、`MEDIA_PROVIDER=mock`，不需要 API Key：

```powershell
python backend/src/main.py -m flow -i "制作一个关于城市夜景的宣传视频"
```

启动 HTTP：

```powershell
python backend/src/main.py -m http -p 5000
```

调用：

```powershell
curl -X POST http://127.0.0.1:5000/run -H "Content-Type: application/json" -d "{\"user_request\":\"制作一个关于城市夜景的宣传视频\"}"
```

带制作方案和素材库：

```powershell
curl -X POST http://127.0.0.1:5000/run -H "Content-Type: application/json" -d "{\"user_request\":\"做一条女装口播种草短视频\",\"asset_library_path\":\"assets/my_library\",\"production_plan\":{\"target_platform\":\"douyin\",\"video_ratio\":\"9:16\",\"resolution\":\"1080p\",\"requirements\":[\"竖屏构图\",\"主体居中\",\"字幕安全区\"]},\"common_video_requirements\":[\"无水印\",\"避免错误文字\",\"人物手指正常\"]}"
```

注册或预览素材库：

```powershell
curl -X POST http://127.0.0.1:5000/assets/register -H "Content-Type: application/json" -d "{\"asset_library_path\":\"assets/my_library\"}"
```

从某个阶段手动重跑：

```powershell
curl -X POST http://127.0.0.1:5000/rerun_stage -H "Content-Type: application/json" -d "{\"stage\":\"retry_loop\",\"target_scene_indexes\":[2],\"state\":{\"asset_library\":{\"items\":{}}},\"human_feedback\":[{\"stage\":\"retry_loop\",\"scene_indexes\":[2],\"instruction\":\"参考图已修复，重新生成第2段，保持竖屏近景，不要水印\"}]}"
```

实际使用时，`state` 放上一次 `/run` 返回的完整结果，或直接放
`asset_library.items` 中的状态快照。

## 使用真实 LLM

`.env`:

```env
LLM_PROVIDER=openai
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
MEDIA_PROVIDER=mock
```

旧 JSON 中的非敏感配置已迁移到 `.env.example`，包括：

- `LLM_MODEL`、`OPENAI_BASE_URL`、`LLM_TEMPERATURE`、`LLM_MAX_TOKENS`
- `VIDEO_MODEL`、`VIDEO_GENERATION_MODE`、`VIDEO_RESOLUTION`、`VIDEO_RATIO`、`VIDEO_DURATION`
- `VIDEO_WATERMARK`、`VIDEO_GENERATE_AUDIO`、`VIDEO_CAMERA_FIXED`、`VIDEO_MAX_WAIT_TIME`
- `IMAGE_MODEL`、`IMAGE_SIZE`、`IMAGE_WATERMARK`、`IMAGE_REFERENCE_COUNT`
- `MAX_RETRIES`、`MIN_QUALITY_SCORE`、`DEFAULT_DURATION`、`PARALLEL_VIDEO_WORKERS`
- `STORAGE_PROVIDER`、`DATABASE_URL`、`MYSQL_*`、`OBJECT_STORAGE_*`、`REDIS_*`

密钥只保留空变量名，例如 `OPENAI_API_KEY=`，不要把真实值提交到仓库。

## 前端接入

后端已开启 CORS，默认允许：

- `http://localhost:3000`
- `http://localhost:5173`

如需调整，在 `.env` 中修改：

```env
BACKEND_CORS_ORIGINS=http://localhost:3000,http://localhost:5173
```

## 主要入口

- `backend/src/main.py`: FastAPI 和 CLI 入口
- `backend/src/graphs/graph.py`: 主 LangGraph
- `backend/src/graphs/loop_graph_retry.py`: 视频生成/质检重试子图
- `backend/src/services/`: LLM 和媒体适配层
- `backend/prompts/`: Markdown 提示词，支持 Jinja 占位符
- `frontend/`: 后续前端目录
