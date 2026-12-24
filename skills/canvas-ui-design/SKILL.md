---
name: canvas-ui-design
description: 设计、实现或排查映作自由画布的 React Flow 卡片、连线、分组、选区提案与保存交互。适用于 /canvas 的工作区和窄屏适配，制作流程调试页位于 /studio。
---

# 映作自由画布交互

## 按交互定位入口

- 从[设计方案](../../docs/映作自由画布设计方案.md)核对创作路径。[CanvasPage](../../frontend/src/features/canvas/CanvasPage.tsx)加载项目和工具目录，[Workspace](../../frontend/src/features/canvas/Workspace.tsx)管理选区、弹层、快捷键和跨页定位。
- 改节点外观时对照 [CanvasCard](../../frontend/src/features/canvas/CanvasCard.tsx)、[CardEditor](../../frontend/src/features/canvas/CardEditor.tsx) 与[画布样式](../../frontend/src/features/canvas/canvas.css)。编辑控件加 `nodrag nopan`，可滚动输入区再加 `nowheel`。单选展开编辑器，多选操作放在[选区工具栏](../../frontend/src/features/canvas/CanvasChrome.tsx)。
- 改尺寸或端口位置时同步[卡片尺寸常量](../../frontend/src/features/canvas/model.ts)和 [CanvasFlow](../../frontend/src/features/canvas/CanvasFlow.tsx) 的 `measured`、`handles`。受控节点在输入时会重建，只有 DOM 端口可能导致连线在重绘后消失。检查缩放后的连线可见性和点击命中。
- [CanvasGroups](../../frontend/src/features/canvas/CanvasGroups.tsx) 将折叠组投影为临时卡片。同向外部连线合并显示，展开后再修改。拖组时把同一位移应用到真实成员。临时 ID 和合并线不能写进文档。

## 保护编辑、版本与执行边界

- [useDocument](../../frontend/src/features/canvas/useDocument.ts) 用对象引用区分文档和布局。拖动、缩放、折叠只换 `layout`，保留 `document` 引用。拖动用同一个 `drag` 键，结束时调用 `endDrag`，视野更新用 `viewport`，避免挤占撤销记录。
- 用 `resolveTool` 按工具 ID 和版本解析卡片。缺失工具保留原件查看和参数只读入口。手工、模板与提案共用 `checkWire` 和 `connect` 校验类型、容量和环路。保留窄屏「添加输入」路径。
- 文字随编辑更新。媒体边固定 `asset_id`，首次有结果时由 `withAsset` 补齐空引用。上游换版只提示「输入有新版」，由用户逐边决定是否更新。
- [导演提案](../../frontend/src/features/canvas/proposals.ts)仅构造新增步骤。取消上游要跳过依赖，应用时用 `commit` 核对修订号和来源，成功后整体写入撤销历史。冲突保留本页草稿。只有[执行逻辑](../../frontend/src/features/canvas/useRuns.ts)在用户确认后提交生成。

## 从仓库根目录验证

在已安装 Chromium 的 Playwright 环境中按改动选用命令。浏览器测试启动独立模拟服务。

```sh
npm --prefix frontend run typecheck
npm --prefix frontend run test:studio -- canvas-groups.spec.ts
npm --prefix frontend run test:studio -- canvas.spec.ts -g "拖图、拉线新建|窄屏|提案|选区导演|缺失工具"
```

对照[分组测试](../../frontend/tests/canvas-groups.spec.ts)和[交互测试](../../frontend/tests/canvas.spec.ts)检查刷新前后的文档、布局和任务数。仅排版时内容修订号不变，应用提案后能一次撤销，取消与冲突均不应提交任务。
