# 视频连贯性与配置系统更新总结

## 更新时间
2026-04-13

## 更新版本
v2.1

## 更新概述
本次更新为视频生产工作流新增了**首尾帧连贯性**和**配置文件系统**两大核心功能，大幅提升视频质量和使用灵活性。

## 核心更新

### 1. 首尾帧连贯性功能

**功能描述**：
- 自动保存每个视频片段的最后一帧
- 将前一场景的最后一帧作为下一场景的首帧
- 确保场景之间的视觉连贯性和平滑过渡

**实现方式**：
```python
# 场景1生成
video_url, response, last_frame_url = client.video_generation(
    content_items=[...],
    return_last_frame=True  # 请求返回最后一帧
)

# 场景2生成（使用场景1的最后一帧）
content_items = [
    ImageURLContent(
        image_url=ImageURL(url=last_frame_url),
        role="first_frame"  # 作为首帧
    ),
    TextContent(text=scene_description)
]
```

**效果提升**：
- ✅ 消除场景跳跃感
- ✅ 提升视觉连贯性
- ✅ 改善观看体验

### 2. 配置文件系统

**功能描述**：
- 支持通过配置文件自定义所有视频生成参数
- 无需修改代码即可调整配置
- 灵活的开关控制

**配置文件位置**：
- **配置文件**: `assets/video_settings.json`
- **示例文件**: `assets/video_settings.example.json`

**配置参数**：

#### 基础配置
```json
{
  "api_key": "YOUR_API_KEY",
  "base_url": "https://ark.cn-beijing.volces.com/api/v3",
  "video_model": "doubao-seedance-1-5-pro-251215",
  "llm_model": "doubao-pro-32k-250510"
}
```

#### 视频生成参数
```json
{
  "video_generation": {
    "resolution": "720p",
    "ratio": "16:9",
    "duration": 5,
    "watermark": false,
    "generate_audio": true,
    "camerafixed": false,
    "max_wait_time": 900
  }
}
```

#### 连贯性配置
```json
{
  "video_consistency": {
    "enable_last_frame": true,      // 首尾帧连贯性（推荐）
    "enable_multi_reference": false, // 多参考图（预留）
    "max_reference_images": 4
  }
}
```

#### 质量检查参数
```json
{
  "quality_check": {
    "min_score": 0.8,
    "max_retries": 3
  }
}
```

## 文件变更

### 新增文件
1. `assets/video_settings.json` - 视频生成配置文件
2. `assets/video_settings.example.json` - 配置文件示例
3. `docs/video-consistency-guide.md` - 连贯性功能使用指南
4. `docs/video-generation-config-guide.md` - 配置文件完整指南

### 修改文件
1. `src/graphs/loop_graph_retry.py`
   - 新增 `find_multi_matching_references` 函数（支持多参考图）
   - 优化 `generate_videos_in_retry_node` 函数（支持连贯性）
   - 新增配置文件读取逻辑
   - 增强日志输出（显示连贯性状态）

2. `AGENTS.md`
   - 更新子图描述
   - 更新技能使用说明
   - 更新核心流程说明
   - 新增 v2.1 特性说明
   - 新增更新记录

## 技术细节

### 首尾帧连贯性流程

```
场景N生成流程：

1. 准备输入
   ├─ 文本描述（必需）
   ├─ 首帧 = 场景N-1的最后一帧（如果N>1）
   └─ 参考图（可选）

2. 调用视频生成API
   ├─ content_items = [首帧, 文本, 参考图]
   ├─ return_last_frame = true
   └─ 其他参数（resolution, ratio等）

3. 获取结果
   ├─ video_url: 生成的视频URL
   ├─ last_frame_url: 最后一帧URL（供下一场景使用）
   └─ 其他元数据
```

### 多参考图支持（预留）

**当前状态**：
- 代码已实现 `find_multi_matching_references` 函数
- 支持从多个参考图中选择最佳匹配
- 当前模型 `doubao-seedance-1-5-pro-251215` 不支持多参考图

**启用方式**（切换模型后）：
```json
{
  "video_model": "doubao-seedance-1-0-lite-i2v-250428",
  "video_consistency": {
    "enable_multi_reference": true,
    "max_reference_images": 4
  }
}
```

### 日志增强

**连贯性模式启动日志**：
```
================================================================================
开始生成视频片段（连贯性模式）
模型: doubao-seedance-1-5-pro-251215
首尾帧连贯性: 启用
多参考图: 禁用（模型不支持）
================================================================================
```

**场景生成日志**：
```
[场景1] 开始处理...
  描述: 阳光穿透稻田的缝隙，镜头缓缓右移...
  时长: 5秒
  ✅ 匹配参考图: 角度=正面视角
  ✅ 生成成功: https://coze-coding-mockdata.tos-cn-beijing.volces.com/video_...
  📸 保存最后一帧: https://coze-coding-project.tos.coze.site/last_frame_...

[场景2] 开始处理...
  描述: 镜头继续右移，进入脱粒车间...
  时长: 5秒
  🔗 使用前一场景最后一帧作为首帧: https://coze-coding-project.tos.coze.site/last_frame_...
  ✅ 匹配参考图: 角度=侧面视角
  ✅ 生成成功: https://coze-coding-mockdata.tos-cn-beijing.volces.com/video_...
  📸 保存最后一帧: https://coze-coding-project.tos.coze.site/last_frame_...
```

## 使用指南

### 快速开始

1. **配置 API Key**：
   ```bash
   cp assets/video_settings.example.json assets/video_settings.json
   # 编辑 assets/video_settings.json，填写您的 API Key
   ```

2. **运行工作流**：
   ```python
   from graphs.graph import main_graph

   result = main_graph.invoke({
       "user_request": "制作一个关于有机稻米生产的宣传视频"
   })

   print(f"最终视频URL: {result['final_video_url']}")
   ```

### 推荐配置

**高质量连贯视频**：
```json
{
  "video_generation": {
    "resolution": "720p",
    "duration": 5,
    "watermark": false,
    "generate_audio": true
  },
  "video_consistency": {
    "enable_last_frame": true
  }
}
```

**快速生成**：
```json
{
  "video_generation": {
    "resolution": "480p",
    "duration": 4,
    "generate_audio": false
  },
  "video_consistency": {
    "enable_last_frame": true
  }
}
```

## 最佳实践

### 1. 分镜描述优化

✅ **推荐**（包含过渡元素）：
```
场景1：阳光穿透稻田的缝隙，镜头缓缓右移
场景2：镜头继续右移，进入脱粒车间
```

❌ **避免**（缺少过渡）：
```
场景1：稻田全景
场景2：工人脱粒
```

### 2. 参考图风格统一

✅ **推荐**：
- 统一艺术风格
- 保持角色一致
- 多角度覆盖

❌ **避免**：
- 风格混乱
- 角色不一致

### 3. 连贯性配置

✅ **推荐**：
- 始终启用 `enable_last_frame`
- 保持一致的 `camerafixed` 设置

## 模型对照表

| 功能 | doubao-seedance-1-5-pro-251215 | doubao-seedance-1-0-lite-i2v-250428 |
|------|-------------------------------|-------------------------------------|
| 首尾帧连贯性 | ✅ 支持 | ✅ 支持 |
| 多参考图 | ❌ 不支持 | ✅ 支持 |
| 返回最后一帧 | ✅ 支持 | ✅ 支持 |
| 视频质量 | 高 | 中 |
| 生成速度 | 中 | 快 |

## 常见问题

### Q1: 如何关闭连贯性功能？
修改配置：
```json
{
  "video_consistency": {
    "enable_last_frame": false
  }
}
```

### Q2: 连贯性会影响生成速度吗？
影响很小，每个场景增加约1-2秒。

### Q3: 如何启用多参考图？
需要切换到支持模型：
```json
{
  "video_model": "doubao-seedance-1-0-lite-i2v-250428",
  "video_consistency": {
    "enable_multi_reference": true
  }
}
```

### Q4: API Key 在哪里获取？
访问：https://console.volcengine.com/ark/region:ark+cn-beijing/apikey

## 后续优化方向

- [ ] 支持自定义转场效果
- [ ] 支持多段连贯性控制
- [ ] 支持连贯性质量评估
- [ ] 支持连贯性预览功能
- [ ] 切换到支持多参考图的模型

## 相关文档

- [视频连贯性功能使用指南](./video-consistency-guide.md)
- [视频生成配置文件完整指南](./video-generation-config-guide.md)
- [参考图匹配优化说明](./reference-image-optimization.md)
- [项目结构说明](../AGENTS.md)

## 总结

本次更新通过引入**首尾帧连贯性**和**配置文件系统**，显著提升了视频质量和使用灵活性：

- **质量提升**：场景过渡更加平滑自然
- **灵活性提升**：支持自定义所有生成参数
- **可维护性提升**：配置与代码分离
- **可扩展性提升**：预留多参考图支持

用户只需配置 API Key 即可开始使用，享受高质量的连贯视频生成体验！
