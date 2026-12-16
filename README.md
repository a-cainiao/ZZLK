# Video Agent Workflow

## 导演工作台

新建项目只需输入主题。工作台会读取文字中的时长、镜头数、画幅、风格、观众与声音要求，缺省项可由本地规则或文本模型补齐。可在创建前逐项调整。选择「仅背景音乐」会跳过旁白，在「镜头素材」中导入配乐后可导出成片。详见[自动规划项目参数](docs/导演工作台.md#自动规划项目参数)。

本机启动后，打开右上角「设置 → 模型与密钥」，可以选用现有环境密钥或管理本机密钥。可先检查连接，再按需试发一条文本或仅启用 1 张图片的额度。具体步骤见 [第一次真实测试](docs/导演工作台.md#第一次真实测试)。

「图片与视频」支持[调整每次真实生图上限](docs/导演工作台.md#调整每次真实生图上限)，填写 0 至 120 的整数，0 表示关闭。也可在执行预览中按本次镜头的用图数量填写，保存后重新预览，确认前不会提交生成请求。

点「08 视频片段 → 视频规格」可为全片或指定镜头选择 Seedance 2.0 Mini、Fast、标准版及清晰度。新工作台默认 Mini 480p，真实视频额度为 0。可以先问导演「这 3 镜用 Mini 480p 和 Fast 720p 各要多少钱」，也可以在预览核对逐镜费用、复用结果和预算。详见[视频规格与费用](docs/导演工作台.md#视频规格与费用)。

使用 [Seedream 5.5](docs/导演工作台.md#使用-seedream-55) 时，请填入完整模型 ID `doubao-seedream-5-5-261028`。工作台会逐张生成，首尾帧占两次生图请求。已完成部分镜头时可以在执行预览中勾选「复用有效结果」。

「映作」工作台是统一入口。导演对话、制作画布、素材库和分镜编辑器使用同一份项目。项目数据默认保存在 `runtime/studio.sqlite3`。开发环境使用一个后端进程。

小说改编或连续短片可以先在「素材库」锁定角色三视图和常驻场景。运行「要素提取」后，也可以在「剧本清单」点「AI 生图」预览一张基准图方案，或点「手动上传」从本地图片建卡。锁定后按实际入画的要素绑定图片。打开「素材画布」可以从角色和场景连线到剧本或独立短片。详见[角色定妆、场景与素材画布](docs/导演工作台.md#角色定妆场景与素材画布)。

在清单中点「添加生图参考」，可以给不同图片指定脸型、服装、体型等用途，用多张设计图制作同一张角色三视图。场景和道具也能分开参考布局或材质。详见[用多张参考图设计同一角色](docs/导演工作台.md#用多张参考图设计同一角色)。

首次使用可发送「做一个15秒的城市夜景宣传视频，设计3个镜头，只给第2镜做首尾帧，暂时不要生成视频」。运行预览应显示前七步、模拟 2 张图片和 0 段视频。也可以选中「完整剧本」粘贴自己的文本，再单独运行「要素提取」与「分镜设计」。

工作台先提取剧本要素，再设计分镜、绑定素材和制作参考帧。新项目按镜头选择首帧或首尾帧。已有项目可在「分镜与时间线」核对每镜要素，或问导演「哪些镜头需要首尾帧？」。只调整设置不会生图。已有首帧时可说「只给第 2 镜补尾帧」。详见 [分镜要素与用图检查](docs/导演工作台.md#分镜要素与用图检查)。

安装依赖后在项目根目录运行 `python scripts/studio_dev.py` 可一键启动前后端并自动避开被占用的端口。默认使用本地规划和模拟工具，生成剪辑清单。要导出 MP4，可以在「镜头素材」导入已有片段，或通过「本地剪辑」拼接视频、添加字幕或离线配音。需要本机安装 FFmpeg 和 ffprobe。完整操作、调试方式与费用开关见 [导演工作台指南](docs/导演工作台.md)。

前后端分离结构：

- `backend/`: LangGraph + FastAPI 后端
- `frontend/`: React + TypeScript + Vite 导演工作台
- `.env.example`: 统一配置模板

部署环境通过环境变量读取配置。本机工作台还支持上面的模型设置。没有本地配置时可复制模板并按需修改。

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

真实生成默认关闭。环境模式下，显式开启 `MEDIA_ALLOW_REAL_VIDEO` 或 `MEDIA_ALLOW_REAL_IMAGES` 后供应商请求可能计费，视频和图片还受 `MEDIA_MAX_REAL_VIDEOS` 与 `MEDIA_MAX_REAL_IMAGES` 限制。环境模式的导演工作台另需 `STUDIO_ENABLE_REAL_MEDIA=true`。本机启动脚本也支持单独在设置页开放临时额度。工作台的真实媒体任务均需逐次预览确认，旧接口没有这个确认步骤。

`.env` 中将媒体后端切到方舟，密钥仍只从环境变量读取：

```env
MEDIA_PROVIDER=volcengine
VOLCENGINE_API_KEY=
VOLCENGINE_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
VIDEO_MODEL=doubao-seedance-2-0-mini-260615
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
- `frontend/`: React/Vite 导演工作台


## 豆包价格
-----图片每张0.3元
------视频------- 
480P      0.5/S
720P      1.0/s
1080P     2.5/s   
4k        5/s
 ### 预计每份视频最低价格 35-40元
