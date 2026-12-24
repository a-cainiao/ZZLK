# Seedream 请求与排查

## 先核对输入顺序和张数

1. **画布**从[节点订单](../../../backend/src/services/canvas_generation.py)查看合并提示词与 `inputs`。上游文字按边顺序排在本卡提示词之前，图片按各边的 `asset_id` 查版本。真实生成会拒绝模拟图和重复的图片文件。图片卡只调用单图接口，要试两个状态，可各建一张卡，再按首尾顺序连到视频卡。
2. **Studio** 的[素材生图](../../../backend/src/services/studio_artwork.py)优先使用标明用途的参考图，再追加选中的角色或卡内基准图。[分镜参考图](../../../backend/src/graphs/nodes/generate_ref_images_node.py)按绑定顺序去重，保留同图关联的多个主体说明。逐张生成尾帧时先把首帧放到输入最前面，去重后重新编号。若尾帧人物变了，先核对实际 `参考图1` 及其说明。
3. **CLI** 在真实调用前筛选 HTTP(S) 图片地址和 `data:image/`，本地路径或 `file://` 不会作为参考图发送。检查过滤后编号是否仍与提示词一致，尤其留意首帧保存到本地后能否参与尾帧请求。

限制分三层核对。画布端口见[工具清单](../../../backend/src/services/canvas_tools.py)，分镜绑定见 [MAX_BOUND_REFERENCES](../../../backend/src/services/studio_assets.py)，模型限制见 [single_output、reference_limit 和 check_references](../../../backend/src/services/seedream.py)。逐张生成尾帧需给首帧预留位置。以实际预览和请求构造结果为准，避免把某款模型的上限套到所有入口。

## 追踪适配器

在[媒体适配层](../../../backend/src/services/media.py)跟踪 `generate_reference_image_pair`、`_build_seedream_image_payload`、`_requests_generate_image`。通过 `POST /images/generations` 提交，业务节点不拼供应商请求。

| 核对项 | 仓库中的行为 |
| --- | --- |
| 单图输出模型 | 单张参考图用字符串，多张用数组。省略 `n` 和组图字段。首尾帧分两次请求，先检查两张输出额度 |
| 支持组图的路径 | 选择 `sequential_pair` 时，组图请求使用 `frame_pair` 提示词和 `max_images=2`。选择 `independent` 时分两次请求 |
| 画幅与格式 | 用 `image_size` 和实际模型核对尺寸。检查适配器是否发送 `output_format`、`optimize_prompt_options`，以及最终的 `response_format`。使用工作台当前启用的方舟配置时，单图输出模型用 `b64_json` 接收图片 |
| 张数与次数 | 预览统计输出张数。组图一次可预占两张，复用合规首帧时只需一张尾帧。用[生成校验](../../../backend/src/services/studio_generation.py)核对目标镜头与可用额度 |

## 文件与部分失败

- 画布和 Studio 通过 [image_input 与 store_generated_image](../../../backend/src/services/studio_generation.py)读取项目原件、转换输入、解码返回值或下载新返回的 HTTPS 文件。[save_image](../../../backend/src/services/studio_assets.py)按内容摘要保存到数据库同级的 `references/{project}/`。通过 `studio-reference://` 文件键核对原件。画布的版本 ID 和文件键含义不同，同一文件可有多个版本记录。
- Studio 首尾帧只保存一张时，会报告 `IncompleteImagePair`。检查「任务与费用」、首帧文件、原镜号与绑定。[恢复逻辑](../../../backend/src/harness/recovery.py)只在符合条件且已核对计费时允许保留首帧。补尾帧属于新请求，重新预览剩余范围。超时或状态不明时停止提交。
- CLI 的 URL 结果按 `IMAGE_SAVE_REMOTE` 决定是否尝试下载。按 `MEDIA_OUTPUT_DIR/reference_images/{run_id}/` 查图片与元数据，核对实际路径、`sequence_index`、尺寸和请求字段。下载失败时可能只剩临时地址。检查配置是否还会上传对象存储。元数据可能含完整请求和响应，对外只提供脱敏摘要。
- CLI 组图明确只返回一张时，代码会尝试用首帧再申请尾帧，额外受[媒体预算](../../../backend/src/services/media_policy.py)限制。核对 `MEDIA_ALLOW_REAL_IMAGES` 与 `MEDIA_MAX_REAL_IMAGES`，后者限制预留张数。若用户授权不含额外请求且无法限制在该范围内，只做离线检查。不要因超时重发或扩大额度。

## 离线验证

从仓库根目录在已激活的 Python 环境中按需运行。以下用例使用模拟服务或拦截网络请求。

```sh
python -m unittest discover -s backend/tests -p "test_generate_ref_images_node.py"
python -m unittest discover -s backend/tests -p "test_studio_models.py" -k seedream
python -m unittest discover -s backend/tests -p "test_media_policy.py"
```

分别核对共享图片编号与首帧复用、单图模型分次提交与失败保留、预算与超时。画布回归另见[节点及版本测试](../../../backend/tests/test_canvas.py)。上述检查不能验证真实出图质量。
