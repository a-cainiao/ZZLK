---
name: comfyui-local-workflow
description: 为映作图片卡或视频卡配置本机 ComfyUI，新增受控工作流模板，排查模型预检、提交、断线取回和 PNG 或 MP4 入库问题。
---

# 本机 ComfyUI 工作流

## 先区分未启用、模板无效和服务不可用

1. 从[本机接入说明](../../docs/映作自由画布设计方案.md#7-本机-comfyui)核对环境。默认启动禁用本机推理，`python scripts/studio_dev.py --comfy` 只启用本机适配器。服务地址是后端所在机器的 `127.0.0.1`，默认端口 8188。启动脚本不会代为安装模型或启动 ComfyUI。
2. 检查 `GET /studio/canvas-tools` 中图片或视频工具的 `targets` 和 `target_issue`。列目录只读取本地配置。目录为空时检查 `CANVAS_COMFY_WORKFLOWS`（默认 `runtime/comfyui`）、重复 ID 和错误 JSON。一份无效模板可能使整批目标不可用。
3. 按输出选择[文生图](../../backend/examples/comfyui/sd-text.json)、[图生图](../../backend/examples/comfyui/sd-image.json)或[首帧视频](../../backend/examples/comfyui/wan-i2v.json)的副本。使用本机已安装的 `.safetensors` 文件名。模板由后端维护，项目只选择模板 ID 和种子。

## 修改模板时

- 在 [Template.check_graph](../../backend/src/services/comfy_templates.py) 对照允许节点、模型字段和占位符。保留 `$prompt`、`$seed`、`$steps`、`$width`、`$height`。需要原图时由 `LoadImage` 使用 `$image`。只保留一个保存节点，批量为 1。文件前缀由服务端生成。
- [单卡预览](../../backend/src/services/canvas_generation.py)将当前上游文字与本卡描述合并。按模板需要接零张或一张原图，图片使用连线固定的版本。禁止使用模拟占位或同时请求云模型。预检按节点类型去重，通过 `/object_info/{class_type}` 查询所需节点与模型。端口或模板内容变化会改变目标摘要，需要重新预览。

## 提交与中断

- 在用户确认后，[本机适配器](../../backend/src/services/comfyui.py)才按需上传图片并调用 `/prompt`。[调度器](../../backend/src/harness/canvas.py)保存 `prompt_id`。断线后有回执就从「任务 → 取回本机任务」查询原作业，不再上传或入队。没有回执时先核对本机队列、历史和输出目录。
- 取回时核对原目标、指定输出节点、文件名前缀和数量。PNG 需匹配画幅尺寸。静音 MP4 还需 FFprobe 核对时长、可解码帧数和帧率。结果不合格时保留回执，停止发布该文件。

## 离线验证

在仓库根目录用隔离的回环测试服务验证协议。下列浏览器命令使用 PowerShell，环境变量仅对本次子进程生效。

```powershell
python -m unittest discover -s backend/tests -p "test_canvas_comfy.py"
cmd /d /c "set STUDIO_TEST_COMFY=1&& npm --prefix frontend run test:studio -- canvas.spec.ts -g 画布本机模型"
```

[接口测试](../../backend/tests/test_canvas_comfy.py)覆盖回执恢复、错误输出和无效模板。测试服务不加载真实权重。仅在目标机器完成实际推理后，才能判断显存占用、速度和输出质量。
