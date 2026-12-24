# 映作项目技能索引

这些技能给维护映作的开发者和编码助手使用。按任务打开对应的 `SKILL.md`，其中包含代码入口、关键约束和验证命令。画布里实际可添加的工具由[服务端清单](backend/src/services/canvas_tools.py)决定。

## 按任务选用

| 想改什么 | 先读哪份技能 | 重点检查 |
| --- | --- | --- |
| 卡片、拉线、分组、选区提案、撤销与自动保存 | [canvas-ui-design](skills/canvas-ui-design/SKILL.md) | React Flow 交互、窄屏操作、布局与内容修订 |
| 新增画布工具、修改端口或参数、兼容旧工程 | [canvas-tool-development](skills/canvas-tool-development/SKILL.md) | 工具版本、输入检查、确认订单、执行器与工程包 |
| 接入本机模型、增加模板、取回中断的 GPU 任务 | [comfyui-local-workflow](skills/comfyui-local-workflow/SKILL.md) | 模板校验、预检、回执恢复和原件验证 |
| 3D Box 布景、灯光、相机、机位参考图 | [stage-3d-development](skills/stage-3d-development/SKILL.md) | Three.js 预览、参数保存、单帧导出 |
| 浏览器代码片头、动效模板、逐帧预览 | [motion-video-development](skills/motion-video-development/SKILL.md) | Canvas 2D 绘制、JPEG 序列和 MP4 编码 |
| 参考图提示词、角色一致性、首尾帧生图 | [seedream-image-workflow](skills/seedream-image-workflow/SKILL.md) | 参考图顺序、模型能力、实际张数和文件落盘 |
| 图生视频、运镜、首尾帧及多图参考请求 | [seedance-i2v-workflow](skills/seedance-i2v-workflow/SKILL.md) | 输入角色、视频规格、费用和供应商回执 |
| 导演工作台任务、预算、暂停续跑和自动交付 | [director-workflow](skills/director-workflow/SKILL.md) | 执行范围、分镜依赖、预占、检查点与恢复 |
| 已有视频的裁切、组片、单镜替换、混音和导出 | [video-editing](skills/video-editing/SKILL.md) | 剪辑草稿、正式时间线、版本固定和 FFmpeg 输出 |

## 跨模块时怎么选

- **从图片拉出两个运镜分支**。如果提案丢线或撤销不完整，查画布交互。如果送给云模型的首尾帧顺序有误，查 Seedance。只有原始参考图本身出错才继续查 Seedream。
- **给图片卡增加本机模型**。先查 ComfyUI 模板与执行目标。已有图片端口可以复用。引入新的输入类型或处理方式时，再查画布工具开发。
- **重拍 3D 机位后只替换成片中的一镜**。先查 3D 参考图版本，再查剪辑中的目标镜头、入点和受影响的审片记录。涉及原任务继续执行时再查导演工作流。

## 维护约定

通用规则见 [AGENTS.md](AGENTS.md)，用户操作见 [README](README.md)。新增项目技能时保持目录名与 YAML 中的 `name` 一致，在 `description` 写清适用场景，并补上本页入口。将供应商细节留在对应技能的 `references/`，将实际执行逻辑留在项目代码中。
