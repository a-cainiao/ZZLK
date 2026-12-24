---
name: canvas-tool-development
description: 在映作中新增或修改自由画布工具，处理端口类型、参数校验、单卡执行、工具版本和工程包兼容。用于服务端工具协议和前后端联调。
---

# 自由画布工具开发

## 选择扩展位置

- 增加同类图片或视频的生成方式时，先检查现有媒体卡能否增加执行目标。只改变工具组合时，优先复用[工作流模板](../../frontend/src/features/canvas/workflows.ts)或[本地提案](../../frontend/src/features/canvas/proposals.ts)。
- 增加独立处理动作时，参考 [`video.trim`](../../backend/src/services/canvas_tools.py)。用稳定的工具 ID、版本、输出类型、各输入上限和严格的 `Parameters` 子类注册。声明依赖、资源队列和传输方式。输入上限用于接线检查，最少需要几个输入由执行前的 `prepare` 检查。
- 当前端口支持 `text`、`image`、`video`，当前执行订单只产出图片或视频。引入新类型前，逐项检查[前端类型和接线](../../frontend/src/features/canvas/model.ts)、[存储与引用](../../backend/src/services/canvas_store.py)、[订单](../../backend/src/services/canvas_orders.py)、原件读写、预览下载和工程包迁移。

## 从工具目录到结果

1. [画布 API](../../backend/src/api/canvas.py) 的 `GET /studio/canvas-tools` 从服务端注册表生成目录。检查 [CardEditor](../../frontend/src/features/canvas/CardEditor.tsx) 是否能直接显示参数。专用浏览器渲染逻辑在 [toolEditors](../../frontend/src/features/canvas/toolEditors.tsx) 显式注册，避免从项目加载任意代码。
2. 在 [canvas_generation](../../backend/src/services/canvas_generation.py) 核对 `EXECUTORS`。复用执行器前先检查它对参数及输出类型的假设。例如当前 [FFmpeg 视频执行器](../../backend/src/services/canvas_transforms.py) 按输出类型区分截图和截取。其他视频处理方式需要显式分派，不能仅注册为同类型输出。
3. `prepare` 按连线顺序处理输入。媒体取边上固定的 `asset_id`，文字取当前文档中的上游内容，在编译订单时冻结。检查原件、范围和执行目标，返回 `Order` 与问题列表。预览时不提交生成。[画布调度](../../backend/src/harness/canvas.py)在运行前重算订单，校验确认、项目与文档修订，按项目和 `request_id` 去重。
4. `generate` 使用已确认的订单和必要的浏览器帧，复核原件后返回新 `Asset`，保留来源、工具版本、参数和输入版本。运行中删除卡片时保留历史结果，避免重新创建卡片或改动正式分镜。

## 兼容与验收

兼容性新增参数给出旧项目可用的默认值。更改已有字段含义时明确版本和迁移策略。当前版本不匹配时，保留旧卡、入线、已选版本和关联模板的只读保护，仍允许查看原件或用作下游输入。普通保存不能凭空新增未知工具。

从仓库根目录按改动范围运行。涉及本地处理时确保 FFmpeg 和 FFprobe 可用。

```sh
python -m unittest discover -s backend/tests -p "test_canvas*.py"
npm --prefix frontend run test:studio -- canvas.spec.ts -g "工具搜索|缺失工具|复用项目模板"
```

给新工具补上非法参数、错误输入、过期预览、重复提交和 ZIP 往返用例。重拍上游后检查旧连线仍固定原版本，缺依赖时检查界面给出具体原因。
