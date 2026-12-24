---
name: seedance-i2v-workflow
description: 在映作中编写或排查 Seedance 图生视频提示词、首尾帧与多图顺序、逐镜规格、方舟任务回执和原片恢复。适用于运镜不稳、计费时长不符或视频任务中断。
---

# 映作的 Seedance 图生视频

## 按创作入口选择输入

- **自由画布**的[视频卡](../../backend/src/services/canvas_generation.py)按连线顺序使用固定版本。首帧模式接一张图，首尾帧接起点和终点，多图参考按图片编号说明用途。选择本机 ComfyUI 模板时走独立执行路径。
- **Studio 正式制作**在[逐镜生成](../../backend/src/tools/production.py)中按镜头选择首帧或首尾帧。核对镜头绑定、已采用参考帧、实际模型和时长。若从[素材画布](../../backend/src/services/asset_video.py)直接生成独立短片，改查已选素材卡、去重后的基准图和动作描述。
- **LangGraph CLI** 的[质检子图](../../backend/src/graphs/loop_graph_retry.py)依据目标镜号、已有片段和质检结果决定生成范围。其配置和预算独立于 Studio，直接运行主图可能继续提交真实请求。

## 把分镜写成连续动作

先写清画面起点、一个主要动作、镜头如何移动及落点。首尾帧要能通过连续动作衔接。显著换景或换人时考虑拆镜。多图输入使用实际顺序中的「图片1」「图片2」，不要把素材编号或文件名写成视觉描述。

> 图片1提供杯子造型与青釉纹理，图片2提供窗边木桌和左侧晨光。近景，镜头缓慢推进。清水从画面右上方注入，水位升至杯口下两厘米后停止。杯柄始终朝右，杯口完整入画，下方留出字幕空间。

[分镜模板](../../backend/prompts/storyboard.md)用 `ai_visual_prompt` 写静态构图，`first_frame_intent`、`last_frame_intent` 写起止状态，`motion_between_frames` 写过渡，`seedance_prompt` 写运镜与动作。精确文案放入 `caption` 供后期处理。素材画布独立短片使用[素材视频模板](../../backend/prompts/asset_video.md)。

## 先核价，再区分查询和重做

调试和提示词调整可用离线测试。真实生成限定在用户授权范围内，画布和 Studio 沿用预览、核价和确认。任务中断先查原回执。提交结果不明时停止新建，质检失败也不自动获得重做授权。

调整请求角色、规格、计费时长，或排查超时、落盘和重试时，读[方舟视频任务与离线用例](references/ark-seedance.md)。
