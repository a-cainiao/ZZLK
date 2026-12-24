---
name: seedream-image-workflow
description: 在映作中编写或排查 Seedream 参考图提示词、素材绑定、首尾帧生成、方舟生图请求与图片保存。适用于角色漂移、参考图错序、缺帧和真实生图额度问题。
---

# 映作的 Seedream 生图

## 先确定图片从哪里来

- **自由画布**的[图片卡](../../backend/src/services/canvas_generation.py)每次生成一张图。检查上游文字、本卡描述、输入边顺序和每条边固定的素材版本。上游换图后，旧分支默认继续用原版。选择本机模板时走 ComfyUI，排查该模板即可。
- **Studio** 的[素材候选图](../../backend/src/services/studio_artwork.py)和[逐镜参考帧](../../backend/src/tools/production.py)分别处理。候选图需另行采用。分镜先核对素材绑定和每镜首帧或首尾帧决策，再按实际复用情况计算张数。
- **LangGraph CLI** 的[参考图节点](../../backend/src/graphs/nodes/generate_ref_images_node.py)按目标镜号、素材匹配和运行配置准备输入。[命令行主图](../../backend/src/graphs/graph.py)还会继续生成视频，且不经过 Studio 付费确认。只测图片时运行离线用例。

## 写出可核对的画面

先按实际图片顺序描述各图用途，再写固定特征与本帧状态。多人共用一张基准图时，沿用同一编号并分别写明人物特征。把需要精确排版的文字留给字幕或后期。

> 参考图1提供青瓷杯的釉色和把手形状，参考图2提供窗边木桌和左侧晨光。固定近景，杯柄朝右，画面下方留出字幕空间。首帧水位在杯底，尾帧水位到杯口下两厘米。只改变水位，杯子和机位保持不动。

单图只保留对应时刻。分镜用 `ai_visual_prompt` 描述静态构图，用 `first_frame_intent`、`last_frame_intent` 描述起止状态，把连续动作写入 `motion_between_frames`。维护模板时分别修改[分镜参考图](../../backend/prompts/reference_image.md)或[素材候选图](../../backend/prompts/asset_reference.md)。

## 验证与提交

调整提示词、修复代码或调试默认使用离线测试。真实生成需在用户已授权的素材及张数范围内执行，画布和 Studio 沿用预览、确认、额度与回执流程。响应不明或只收到首帧时先查原请求，避免重复计费。

修改请求、核对组图能力、处理缺帧或检查文件时，读[方舟图片适配与离线用例](references/ark-seedream.md)。
