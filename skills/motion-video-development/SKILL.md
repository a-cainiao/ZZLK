---
name: motion-video-development
description: 开发或排查映作自由画布的代码片头（motion.title），用于 Canvas 2D 动效模板、标题排版、按帧预览、JPEG 序列提交和 FFmpeg 静音 MP4 导出。
---

# 浏览器代码片头

## 从标题输入到可复现的画面

- [工具定义](../../backend/src/services/canvas_tools.py)中的 `motion.title` 接收最多一张文本卡。[订单准备](../../backend/src/services/canvas_generation.py)优先取上游文字，合并连续空白后要求标题 1 至 32 字。副标题最多 36 字。绘制时读取已确认的 `quote.prompt` 和 `quote.params`。
- 增加风格时同步 `TitleParameters.theme` 与 [MotionTitle](../../frontend/src/features/canvas/MotionTitle.tsx) 的绘制分支。通用表单读取服务端枚举。专用编辑器通过[本地注册表](../../frontend/src/features/canvas/toolEditors.tsx)加载，工程只存参数，不执行用户脚本或工程中的模块路径。
- 播放、拖帧和导出共用 `drawFrame(ctx, quote, frame)`。用 `frame / (fps * duration - 1)` 计算进度，让首尾帧对应 0 和 1。逐帧求值应能随机跳转，粒子用确定性采样，时间戳只用于预览播放调度。
- 每帧配对 `save` 和 `restore`，避免透明度、阴影和混合模式污染下一帧。导出等待 `document.fonts.ready`。新增排版时检查长中文、拉丁字母与两行标题，留出副标题空间并考虑系统字体差异。

## 核对上传与编码协议

- [useRuns](../../frontend/src/features/canvas/useRuns.ts) 在确认后调用 `titleFrames`，逐帧检查取消信号，提交前复查文档修订。绘制阶段可以取消。提交后通过任务历史核对，避免重复入队。
- [帧上传接口](../../backend/src/api/canvas.py)接收 `/frames/run` 的 multipart 表单。一个 `request` 字段包含序列化请求，重复的 `frame` 字段按帧号升序追加 JPEG。[任务入口](../../backend/src/harness/canvas.py)按已确认订单复核帧数。
- [canvas_render](../../backend/src/services/canvas_render.py)规定横版 1280×720、竖版 720×1280、方形 960×960。单帧最多 512 KiB，整组最多 24 MiB。当前 5 秒、24 fps，共 120 帧，输出 H.264、yuv420p、无音轨。
- 改时长或帧率时同步服务端订单、表单文件数上限、编码参数、编辑器摘要及测试。增加高频纹理时同时检查单帧大小和总上传量。

## 从仓库根目录验证

在项目 Python 环境运行。确认 PATH 中有支持 libx264 的 FFmpeg 和 FFprobe，Playwright 已安装 Chromium。缺少媒体工具时用例可能跳过。

```sh
npm --prefix frontend run typecheck
python -m unittest discover -s backend/tests -p test_canvas.py -k test_code_motion
npm --prefix frontend run test:studio -- canvas.spec.ts -g "浏览器代码片头"
```

[后端用例](../../backend/tests/test_canvas.py)检查脚本参数、真实模型调用和非法帧被拒绝。[浏览器用例](../../frontend/tests/canvas.spec.ts)下载横竖版文件，用 FFprobe 核对流、帧数和时长，再验证截图和工程包往返。改动效时另查首帧、中间帧及尾帧，确保拖帧与成片内容一致。
