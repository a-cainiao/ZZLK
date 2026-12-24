---
name: video-editing
description: 在映作中开发或排查 FFmpeg 本地剪辑、画布剪辑草稿、候选短片组片、单镜替换与正式时间线。适用于已有媒体的裁切、排序、混音和导出。
---

# 映作剪辑与组片

## 先按产物选择入口

- 临时合成从 [LocalEdit](../../frontend/src/features/studio/LocalEdit.tsx) 和 [本地剪辑 API](../../backend/src/api/local_edit.py) 查起。`POST /studio/local-edit` 按表单 `clips` 顺序处理 1–60 段，单文件上限 256 MiB，合计 512 MiB。下载链接有效 30 分钟，合成不写入项目。
- 画布截图和截取使用 [画布转换](../../backend/src/services/canvas_transforms.py)。从连线固定的素材版本读取原件，重新核对摘要和取样范围，写入独立产物，保留上游文件。
- 项目剪辑从 [CutTray](../../frontend/src/features/canvas/CutTray.tsx) 和 [画布组片](../../backend/src/harness/canvas_edit.py) 进入。每次加入都分配独立 `id`，保留 `asset_id`、`offset` 和 `duration`。同一原片可以出现多次，调序时按片段 ID 定位。

## 保持草稿和正式制作分开

1. 草稿最多 60 段，每段至少 1 秒，按毫秒保存。预览前先保存画布。通过 `/studio/projects/{project}/canvas/edit` 读取正式画幅、镜头和锁定状态。
2. 初次建分镜复用 [assembly.propose](../../backend/src/agents/assembly.py)。按真实原片时长检查入点和画幅，长片按每镜最多 60 秒拆分。已有正式分镜时，使用 [prepare_adoption](../../backend/src/services/studio_choices.py) 核对指定镜头及受影响的全部剪辑位置。
3. `POST …/edit/preview` 只计算影响。确认后向 `…/edit/apply` 提交同一请求和 `X-Studio-Confirm`，复核画布、项目修订和原件。遇到冲突应重新预览，禁止自动覆盖锁定镜头或延续旧授权。
4. 两个入口共用 [正式写入动作](../../backend/src/harness/clip_edits.py)。用 [剪辑决定](../../backend/src/services/studio_edit.py) 的 `scene_index` 和 `version_id` 核对用片。画布撤销仅作用于草稿，正式修改由项目历史管理。

## 检查实际输出

- 在 [本地渲染服务](../../backend/src/services/local_edit.py) 保留输入格式限制、参数列表和超时。通过 [项目媒体服务](../../backend/src/services/project_media.py) 管理项目内文件。用 FFprobe 核对时长、画幅和音轨，区分模拟清单与真实 MP4。
- 用 B、A、B 组片，再只替换第一镜。检查第三镜、锁定项和原始版本保持不变。更改入点后，检查旧确认无法应用，相关审片区间需重新核对。

在仓库根目录激活 Python 3.12 环境后，按改动范围选择测试。重复组片用例需要在 PATH 中找到 FFmpeg 和 FFprobe，否则会跳过。

```sh
python -m unittest discover -s backend/tests -p "test_local_edit_*.py"
python -m unittest discover -s backend/tests -p "test_studio_assembly.py"
python -m unittest discover -s backend/tests -p "test_canvas.py" -k cut_draft
npm --prefix frontend run test:studio -- canvas.spec.ts -g "重复组片"
```
