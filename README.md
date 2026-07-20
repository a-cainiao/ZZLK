# Video Agent Workflow

前后端分离结构：

- `backend/`: LangGraph + FastAPI 后端
- `frontend/`: React + TypeScript + Vite 前端控制台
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

启动前端：

```powershell
cd frontend
npm install
npm run dev
```

默认前端地址为 `http://127.0.0.1:5173`。如果端口被占用，可以指定其他端口：

```powershell
npx vite --host 0.0.0.0 --port 5175 --strictPort
```

开发环境下前端通过 Vite 代理访问后端：`/api/* -> http://127.0.0.1:5000/*`。

调用：

```powershell
curl -X POST http://127.0.0.1:5000/run -H "Content-Type: application/json" -d "{\"user_request\":\"制作一个关于城市夜景的宣传视频\"}"
```

带制作方案和素材库：

```powershell
curl -X POST http://127.0.0.1:5000/run -H "Content-Type: application/json" -d "{\"user_request\":\"做一条女装口播种草短视频\",\"asset_library_path\":\"assets/my_library\",\"production_plan\":{\"target_platform\":\"douyin\",\"video_ratio\":\"9:16\",\"resolution\":\"480p\",\"requirements\":[\"竖屏构图\",\"主体居中\",\"字幕安全区\"]},\"common_video_requirements\":[\"无水印\",\"避免错误文字\",\"人物手指正常\"]}"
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

单节点运行：

```powershell
curl -X POST http://127.0.0.1:5000/run_stage -H "Content-Type: application/json" -d "{\"stage\":\"outline_gen\",\"stage_input\":{\"user_request\":\"制作一个关于城市夜景的宣传视频\"},\"model_configs\":{\"outline_gen\":{\"provider\":\"mock\",\"model\":\"mock-outline\"}}}"
```

编辑上一节点产物后继续下一节点：

```powershell
curl -X POST http://127.0.0.1:5000/run_stage -H "Content-Type: application/json" -d "{\"stage\":\"story_gen\",\"state\":{\"user_request\":\"制作一个关于城市夜景的宣传视频\",\"outline\":\"旧大纲\"},\"state_patch\":{\"outline\":\"用户手动修改后的视频大纲\"}}"
```

独立运行分镜节点时，可直接传入完整故事/视频内容和制作参数：

```powershell
curl -X POST http://127.0.0.1:5000/run_stage -H "Content-Type: application/json" -d "{\"stage\":\"storyboard\",\"stage_input\":{\"story\":\"用户确认后的完整故事/视频内容\",\"production_plan\":{\"target_platform\":\"douyin\",\"video_ratio\":\"9:16\",\"resolution\":\"480p\",\"requirements\":[\"竖屏构图\",\"节奏快\"]},\"common_video_requirements\":[\"无水印\"]}}"
```

`model_configs` 可以按节点覆盖 LLM 配置；参考图节点额外支持 `image_model`，视频片段节点额外支持 `video_model`。

## 使用真实 LLM

`.env`:

```env
LLM_PROVIDER=openai
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
MEDIA_PROVIDER=mock
```

## 使用火山方舟视频生成

`.env` 中将媒体后端切到方舟，密钥仍只从环境变量读取：

```env
MEDIA_PROVIDER=volcengine
VOLCENGINE_API_KEY=
VOLCENGINE_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
VIDEO_MODEL=doubao-seedance-2-0-260128
VIDEO_GENERATION_MODE=first_last_frame
VIDEO_RATIO=adaptive
VIDEO_RESOLUTION=480p
VIDEO_DURATION=5
VIDEO_RETURN_LAST_FRAME=true
VIDEO_POLL_INTERVAL=10
VIDEO_MAX_WAIT_TIME=900
```

`VIDEO_GENERATION_MODE` 可选：

- `first_last_frame`: 首尾帧图生视频，适合强叙事衔接
- `first_frame_only`: 首帧图生视频，适合从单张参考图动起来
- `reference_image`: Seedance 2.0 多参考图生视频，最多按顺序传入 9 张图片
- `text_only`: 文生视频

图生视频建议让输入图比例贴近输出比例；使用 Seedance 2.0 时可优先设置 `VIDEO_RATIO=adaptive`，降低首尾帧和输出尺寸不一致导致的画面跳变风险。项目内沉淀的调用技巧见 `skills/seedance-i2v-workflow/SKILL.md`。

## 接入阿里云 OSS

项目使用 OSS Python SDK V2 上传真实媒体工件。`MEDIA_PROVIDER=mock` 时不会触发任何 OSS 调用；使用真实媒体服务时，下载的参考图、元数据、视频片段和素材库清单会在生成后上传。

在 `.env` 中配置 RAM 用户（建议最小权限，只授予目标 Bucket 的读写权限）：

```env
OBJECT_STORAGE_PROVIDER=oss
OBJECT_STORAGE_BUCKET=your-bucket
OBJECT_STORAGE_REGION=cn-hangzhou
OBJECT_STORAGE_ENDPOINT=https://oss-cn-hangzhou.aliyuncs.com
OBJECT_STORAGE_ACCESS_KEY_ID=
OBJECT_STORAGE_ACCESS_KEY_SECRET=
OBJECT_STORAGE_PREFIX=video-agent
# 公共 Bucket、绑定的自定义域名或 CDN 域名；留空时返回 Bucket 的默认访问地址。
OBJECT_STORAGE_PUBLIC_BASE_URL=https://your-bucket.oss-cn-hangzhou.aliyuncs.com
```

Endpoint 不是必填项，SDK V2 会依据 `OBJECT_STORAGE_REGION` 自动构造默认公网 Endpoint。若使用已绑定的自定义域名作为 Endpoint，另设 `OBJECT_STORAGE_USE_CNAME=true`。生产环境不应提交 AccessKey；建议通过部署环境变量或 RAM 临时凭证注入。

HTTP 接口：

```powershell
# 上传 multipart 文件；key 相对 OBJECT_STORAGE_PREFIX，可不传以自动生成。
curl.exe -X POST http://127.0.0.1:5000/storage/objects -F "file=@C:\Users\Administrator\Desktop\待办清单.txt" -F "key=manual-tests/todo-list.txt"

# 按前缀分页查询；使用响应中的 next_continuation_token 获取下一页。
curl.exe "http://127.0.0.1:5000/storage/objects?prefix=manual-tests/&max_keys=100"
```

旧 JSON 中的非敏感配置已迁移到 `.env.example`，包括：

- `LLM_MODEL`、`OPENAI_BASE_URL`、`LLM_TEMPERATURE`、`LLM_MAX_TOKENS`
- `VIDEO_MODEL`、`VIDEO_GENERATION_MODE`、`VIDEO_RESOLUTION`、`VIDEO_RATIO`、`VIDEO_DURATION`
- `VIDEO_WATERMARK`、`VIDEO_GENERATE_AUDIO`、`VIDEO_CAMERA_FIXED`、`VIDEO_MAX_WAIT_TIME`
- `VIDEO_POLL_INTERVAL`、`VIDEO_RETURN_LAST_FRAME`、`VIDEO_SERVICE_TIER`、`VIDEO_CALLBACK_URL`
- `IMAGE_MODEL`、`IMAGE_SIZE`、`IMAGE_WATERMARK`、`IMAGE_REFERENCE_COUNT`
- `MAX_RETRIES`、`MIN_QUALITY_SCORE`、`DEFAULT_DURATION`、`PARALLEL_VIDEO_WORKERS`
- `STORAGE_PROVIDER`、`DATABASE_URL`、`MYSQL_*`、`OBJECT_STORAGE_*`、`REDIS_*`

密钥只保留空变量名，例如 `OPENAI_API_KEY=`，不要把真实值提交到仓库。

## 前端接入

前端技术栈：

- React + TypeScript + Vite
- Tailwind CSS
- shadcn/ui 源码组件
- TanStack Query
- Zustand
- React Router

前端默认使用 `VITE_API_BASE_URL=/api`，由 Vite dev server 代理到后端，因此本地开发通常不需要额外处理 CORS。

后端也已开启 CORS，默认允许：

- `http://localhost:3000`
- `http://localhost:5173`
- `http://localhost:5175`

如需调整，在 `.env` 中修改：

```env
BACKEND_CORS_ORIGINS=http://localhost:3000,http://localhost:5173,http://localhost:5175
```

## 主要入口

- `backend/src/main.py`: FastAPI 和 CLI 入口
- `backend/src/graphs/graph.py`: 主 LangGraph
- `backend/src/graphs/loop_graph_retry.py`: 视频生成/质检重试子图
- `backend/src/services/`: LLM 和媒体适配层
- `backend/prompts/`: Markdown 提示词，支持 Jinja 占位符
- `frontend/`: React/Vite 前端控制台
- `frontend/legacy/`: 旧静态 HTML 预览页


## 豆包价格
-----图片每张0.3元
------视频------- 
480P      0.5/S
720P      1.0/s
1080P     2.5/s   
4k        5/s
 ### 预计每份视频最低价格 35-40元
