# 视频生成配置说明

## 配置文件位置
- **配置文件**: `assets/video_settings.json`
- **示例文件**: `assets/video_settings.example.json`

## 快速开始

1. **复制示例文件**:
   ```bash
   cp assets/video_settings.example.json assets/video_settings.json
   ```

2. **填写您的 API Key**:
   ```json
   {
     "api_key": "您的火山引擎API Key"
   }
   ```

3. **获取 API Key**: https://console.volcengine.com/ark/region:ark+cn-beijing/apikey

## 配置参数说明

### 1. 基础配置

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `api_key` | string | 必填 | 火山引擎 API Key |
| `base_url` | string | https://ark.cn-beijing.volces.com/api/v3 | API 基础 URL |
| `video_model` | string | doubao-seedance-1-5-pro-251215 | 视频生成模型 |
| `llm_model` | string | doubao-pro-32k-250510 | 质量评估大模型 |

### 2. 视频生成参数 (video_generation)

| 参数 | 类型 | 默认值 | 说明 | 可选值 |
|------|------|--------|------|--------|
| `resolution` | string | "720p" | 视频分辨率 | "480p", "720p", "1080p" |
| `ratio` | string | "16:9" | 视频比例 | "16:9", "9:16", "1:1", "4:3", "3:4", "21:9" |
| `duration` | int | 5 | 视频时长（秒） | 4-12 |
| `watermark` | bool | false | 是否添加水印 | true, false |
| `generate_audio` | bool | true | 是否生成音频 | true, false |
| `camerafixed` | bool | false | 是否固定相机 | true, false |
| `max_wait_time` | int | 900 | 最大等待时间（秒） | 1-3600 |

### 3. 视频连贯性参数 (video_consistency)

| 参数 | 类型 | 默认值 | 说明 | 推荐值 |
|------|------|--------|------|--------|
| `enable_last_frame` | bool | true | 是否启用首尾帧连贯性 | **true**（强烈推荐） |
| `enable_multi_reference` | bool | false | 是否启用多参考图 | false（当前模型不支持） |
| `max_reference_images` | int | 4 | 最大参考图数量 | 1-4 |
| `transition_frames` | int | 3 | 转场帧数 | 1-5 |

#### 连贯性功能详解

**首尾帧连贯性** (`enable_last_frame`):
- **功能**: 使用前一场景的最后一帧作为下一场景的首帧
- **优势**: 确保场景之间的视觉连贯性，避免跳跃感
- **实现**: 自动保存每个视频片段的最后一帧，传递给下一个片段
- **推荐**: **始终启用**

**多参考图** (`enable_multi_reference`):
- **功能**: 每个场景使用多张参考图生成视频
- **限制**: 当前模型 `doubao-seedance-1-5-pro-251215` **不支持**此功能
- **未来**: 可切换到支持模型后启用
- **当前设置**: `false`

### 4. 质量检查参数 (quality_check)

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `min_score` | float | 0.8 | 最低质量分数（0-1） |
| `max_retries` | int | 3 | 最大重试次数 |

## 模型能力对照表

| 功能 | doubao-seedance-1-5-pro-251215 | doubao-seedance-1-0-lite-i2v-250428 |
|------|-------------------------------|-------------------------------------|
| 文本生视频 | ✅ | ✅ |
| 首帧生视频 | ✅ | ✅ |
| 首尾帧生视频 | ✅ | ✅ |
| **多参考图** | ❌ | ✅ |
| 视频质量 | 高 | 中 |
| 生成速度 | 中 | 快 |

## 推荐配置

### 配置1：高质量连贯视频（推荐）
```json
{
  "video_generation": {
    "resolution": "720p",
    "duration": 5,
    "watermark": false
  },
  "video_consistency": {
    "enable_last_frame": true,
    "enable_multi_reference": false
  }
}
```

### 配置2：快速生成
```json
{
  "video_generation": {
    "resolution": "480p",
    "duration": 4
  },
  "video_consistency": {
    "enable_last_frame": true
  }
}
```

### 配置3：短视频（9:16）
```json
{
  "video_generation": {
    "resolution": "720p",
    "ratio": "9:16",
    "duration": 6
  },
  "video_consistency": {
    "enable_last_frame": true
  }
}
```

## 注意事项

1. **API Key 安全**
   - ⚠️ 不要将 `video_generation_config.json` 提交到 Git
   - ⚠️ 已添加到 `.gitignore`

2. **模型限制**
   - 当前模型不支持多参考图功能
   - 如需多参考图，请切换到 `doubao-seedance-1-0-lite-i2v-250428`

3. **连贯性建议**
   - 始终启用 `enable_last_frame` 以获得最佳连贯性
   - 场景描述应包含过渡元素（如"镜头缓缓移动"）

4. **性能优化**
   - 使用 `resolution: "480p"` 可加快生成速度
   - 使用 `duration: 4` 可减少生成时间
   - 并发生成数量建议不超过 3 个

## 常见问题

### Q1: 如何启用多参考图？
**A**: 需要切换到支持模型并修改配置：
```json
{
  "video_model": "doubao-seedance-1-0-lite-i2v-250428",
  "video_consistency": {
    "enable_multi_reference": true
  }
}
```

### Q2: 如何提升视频连贯性？
**A**:
1. 启用 `enable_last_frame: true`
2. 在分镜描述中添加过渡元素
3. 确保参考图风格一致
4. 使用相同的 `camerafixed` 设置

### Q3: 如何加快生成速度？
**A**:
1. 降低分辨率到 `480p`
2. 减少视频时长到 `4` 秒
3. 禁用音频生成 `generate_audio: false`
4. 使用更轻量的模型

### Q4: API Key 哪里获取？
**A**: 访问 https://console.volcengine.com/ark/region:ark+cn-beijing/apikey

### Q5: 生成的视频有水印怎么办？
**A**: 修改配置：
```json
{
  "video_generation": {
    "watermark": false
  }
}
```

## 技术支持

如有问题，请查看：
1. 火山引擎官方文档: https://www.volcengine.com/docs/82379
2. 视频生成技能文档: `/skills/public/prod/video-generation/`
3. 项目日志: `/app/work/logs/bypass/app.log`
