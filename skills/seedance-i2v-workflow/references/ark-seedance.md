# Seedance 请求与原片恢复

## 对照实际输入

[媒体适配层](../../../backend/src/services/media.py)的 `_build_seedance_content` 先放 `type=text`，再依次加入 `type=image_url`，图片地址位于 `image_url.url`。当前实现没有视频或音频参考输入。

| 模式 | 检查要点 |
| --- | --- |
| `first_frame_only` | `role=first_frame` 锚定起点。检查首帧是否已经呈现了本应在片尾完成的动作 |
| `first_last_frame` | 依次使用 `first_frame` 和 `last_frame`。检查画幅、主体数量、视角和光线，避免用普通素材代替缺失的尾帧 |
| `reference_image` | 图片统一标为 `reference_image`，不与首尾帧混用。检查[画布订单](../../../backend/src/services/canvas_generation.py)或[素材短片订单](../../../backend/src/services/asset_video.py)里的模型限制、图片顺序和总大小 |
| `text_only` | 仅独立适配器配置支持。CLI 过滤掉所有不可用图片后也会只剩文字，出现主体漂移时先看实际 `content` |

画布和 Studio 的真实输入由 [image_input](../../../backend/src/services/studio_generation.py)读取项目已保存的图片，转换为数据地址。CLI 适配器能识别 HTTP(S)、`asset://`、`data:image/`，会过滤 `file://` 和 `mock://`。多图按去重后的实际顺序编号。遇到首尾错位，先检查显式帧字段，再检查旧版位置回退逻辑。

## 规格与计费

- 自由画布以卡片选择和服务端模型配置为准。预览展示合并后的文字、图片版本、画幅、分辨率、时长与估价。云端视频卡使用静音会话，ComfyUI 模板另有约束。
- Studio 正式制作按 [shot_spec](../../../backend/src/services/seedance.py) 解析本次逐镜选择、本次统一选择、项目逐镜覆盖、项目默认和服务端默认。以 `validate_spec` 和 `resolutions` 核对组合，勿从型号名称推测可用清晰度。
- 在[视频计价](../../../backend/src/services/video_cost.py)中对照 `duration` 和 `request_duration`。启用短镜补足且符合规则时，服务端按请求长度估价，剪辑保留原分镜长度。[制作工具](../../../backend/src/tools/production.py)会追加[保持结束构图的要求](../../../backend/prompts/reference_image.md)。价格未知时显示未知，存在预算限制时阻止未能核价的提交。估价与最终账单分开记录。
- CLI 使用[运行配置](../../../backend/src/settings.py)。核对 `VIDEO_GENERATION_MODE`、`VIDEO_RATIO`、时长和参考帧配置是否一致。`_build_seedance_payload` 按模型和会话决定实际字段，避免把回调地址、返回尾帧、服务等级或自动时长设成所有入口的固定值。

## 中断时沿原任务排查

1. **只创建一次。** `_ark_create_task` 用 HTTP 向 `/contents/generations/tasks` 提交。记录画布 `request_id` 或制作镜号、供应商 `task_id` 和脱敏状态。提交超时、无编号或响应异常时先核对已有任务和费用，禁止切换传输方式重发。
2. **按原编号查询。** `_ark_wait_for_task` 按轮询间隔和等待上限查询。对照适配器中的终态集合。排队、运行中、查询超时都不代表未提交。已取得编号的画布云任务或 Studio 任务可在「任务与费用」按记录核对，[恢复逻辑](../../../backend/src/harness/recovery.py)优先读取已保存文件，符合条件时仅查询原任务。画布的「取回本机任务」用于 ComfyUI。
3. **核实原件。** 画布和 Studio 用 [store_generated_clip](../../../backend/src/services/studio_generation.py)下载并经[项目媒体服务](../../../backend/src/services/project_media.py)导入。核对 `studio-clip://` 对应的 `footage/{project}/` 文件、摘要、尺寸和时长。仅在响应提供用量且有对应价格时按用量算费。排查时避免粘贴密钥、临时下载地址、图片数据或完整响应。
4. **单独核对 CLI 结果。** 仅启用 OSS 时，`_archive_remote_media` 才尝试下载并转存视频和返回的尾帧。未启用或转存失败时可能只有供应商临时地址。串行生成中，本镜没有首帧时才有机会用上一段返回的尾帧。并行生成不传递上一段结果。

## 质检与重复提交

Studio 逐镜调用生成函数，画布按卡确认。两者都不使用 CLI 的整条质检重试子图。CLI 的[阶段执行器](../../../backend/src/graphs/stages.py)让并发和各轮共享[媒体预算](../../../backend/src/services/media_policy.py)。[重试子图](../../../backend/src/graphs/loop_graph_retry.py)仅对目标镜头与质检失败镜头的交集重做，受 `MAX_RETRIES` 约束。若授权只涵盖首次生成，独立运行前关闭质量重做，核对 `MEDIA_ALLOW_REAL_VIDEO` 与 `MEDIA_MAX_REAL_VIDEOS`。不要为排查状态不明的请求重跑主图。

## 离线验证

从仓库根目录在已激活的 Python 环境中按需运行。测试使用模拟服务或拦截供应商请求。

```sh
python -m unittest discover -s backend/tests -p "test_studio_video.py"
python -m unittest discover -s backend/tests -p "test_media_policy.py"
python -m unittest discover -s backend/tests -p "test_canvas.py" -k branch_preview
```

分别检验逐镜核价与确认、超时及质检范围、画布分支与请求去重。真实画面连续性仍需用实际原片检查。
