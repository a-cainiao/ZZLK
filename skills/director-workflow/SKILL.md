---
name: director-workflow
description: 在映作导演工作台开发或排查任务规划、逐镜调度、资源队列、预算预占、暂停续跑、回执核对和一次自动交付。用于正式制作任务及中断恢复。
---

# 映作导演任务

## 追踪计划和执行范围

- 对照 [工作台 API](../../backend/src/api/studio.py) 与 [任务面板](../../frontend/src/features/studio/TaskPanel.tsx)。项目接口以 `/studio/projects/{project}` 为前缀。`/chat` 可能返回计划、只读报告或已保存的修改，先核对实际响应类型。
- 用 [导演解析](../../backend/src/agents/director.py) 识别约束，对照 [Studio 步骤与依赖](../../backend/src/graphs/studio.py) 确定工作台范围。独立 CLI 使用 [LangGraph 主图](../../backend/src/graphs/graph.py)，自由画布单卡执行由 [画布调度](../../backend/src/harness/canvas.py) 负责。
- 在 [Harness](../../backend/src/harness/studio.py) 跟踪 `preview → start → _run`。对照预览中的 `scopes`、`reused`、`after_pause`、`held` 与实际委派。全片步骤用 `[0]`，逐镜编号从 1 开始。按 [目标规则](../../backend/src/harness/goals.py) 区分缺素材、人工审核、失败和完成。
- 通过 `/preview` 重新核价，真实媒体在 `/run` 校验确认凭据。项目修订、模型或付费范围变动后重新预览。保留用户禁令、镜头锁定、审片要求及任务预算。

## 核对中断和恢复

1. 查 [任务账本](../../backend/src/services/studio_runtime.py) 中的项目租约、资源队列与媒体操作。`StudioStore.save` 把启动版本、租约和预占放在同一事务。区分跨轮次的目标 ID 与每轮独立的作业 ID。
2. 暂停时让已返回的工作保存检查点。通过 [续跑逻辑](../../backend/src/harness/continuation.py) 和 `/resume-preview` 从剩余步骤重算本轮。按镜头缩小范围需先完成分镜，未选择的待办通过 `rejoin` 合回，避免重跑已完成的支路。
3. 通过 `/usage` 查费用与回执。`unknown` 先核对供应商记录，禁止自动重发。`submitted` 或 `stored` 通过 [核对服务](../../backend/src/harness/recovery.py) 取回原任务或验证已落盘文件。原镜头条件变化时保留候选，避免覆盖新版本。
4. 对本地失败使用 `/retry-preview` 检查单步范围。通过 [一次自动交付](../../backend/src/harness/auto_delivery.py) 复核授权与待补输入，仅在原条件满足时触发一次本地导出。

## 针对性验证

从仓库根目录使用 Python 3.12 和隔离测试运行。按范围选取命令，避免用真实媒体订单复现故障。

```sh
python -m unittest discover -s backend/tests -p "test_studio_continuation.py"
python -m unittest discover -s backend/tests -p "test_studio_goals.py" -k receipt -k lease
python -m unittest discover -s backend/tests -p "test_studio_auto_delivery.py"
npm --prefix frontend run test:studio -- studio-goals.spec.ts -g "断点|继续声音支路"
```

验收时比较恢复前后的待办、费用和原件版本。具体对话样例见[导演任务与交付](../../docs/导演任务与交付.md)。
