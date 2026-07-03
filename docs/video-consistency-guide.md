# 视频连贯性功能使用指南

## 概述

本次更新为视频生产工作流新增了 **首尾帧连贯性** 功能，确保生成的视频片段之间视觉连贯，避免跳跃感。

## 核心功能

### 1. 首尾帧连贯性

**原理**：
- 每个视频片段生成时，会返回最后一帧的图片
- 下一片段生成时，使用上一片段的最后一帧作为首帧
- 确保场景之间的平滑过渡

**优势**：
- ✅ 消除场景之间的跳跃感
- ✅ 保持视觉连贯性
- ✅ 提升最终视频质量

**效果对比**：

| 功能 | 无连贯性 | 有连贯性 |
|------|---------|---------|
| 场景过渡 | 跳跃、不自然 | 平滑、自然 |
| 视觉体验 | 差 | 优秀 |
| 观看舒适度 | 低 | 高 |

### 2. 配置文件系统

**功能**：通过配置文件自定义所有视频生成参数

**位置**：`assets/video_settings.json`

**优势**：
- ✅ 无需修改代码即可调整参数
- ✅ 支持模型切换
- ✅ 灵活配置连贯性开关

## 快速开始

### 步骤1：配置 API Key

1. 复制示例文件：
   ```bash
   cp assets/video_settings.example.json assets/video_settings.json
   ```

2. 编辑配置文件，填写您的 API Key：
   ```bash
   vi config/video_generation_config.json
   ```

3. 修改以下字段：
   ```json
   {
     "api_key": "您的火山引擎API Key"
   }
   ```

### 步骤2：获取 API Key

访问：https://console.volcengine.com/ark/region:ark+cn-beijing/apikey

### 步骤3：验证配置

运行测试脚本：
```bash
python scripts/test_video_generation.py
```

## 配置说明

### 连贯性配置

```json
{
  "video_consistency": {
    "enable_last_frame": true,      // 启用首尾帧连贯性（推荐）
    "enable_multi_reference": false, // 多参考图（当前模型不支持）
    "max_reference_images": 4,      // 最大参考图数量
    "transition_frames": 3           // 转场帧数
  }
}
```

### 推荐配置

**高质量连贯视频**：
```json
{
  "video_generation": {
    "resolution": "720p",
    "ratio": "16:9",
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

## 使用示例

### 示例1：基本使用

```python
from graphs.graph import main_graph

result = main_graph.invoke({
    "user_request": "制作一个关于有机稻米生产的宣传视频"
})

print(f"最终视频URL: {result['final_video_url']}")
```

### 示例2：查看连贯性信息

生成的视频片段包含连贯性信息：
```json
{
  "scene_index": 1,
  "video_url": "https://...",
  "description": "阳光穿透稻田...",
  "duration": 5,
  "last_frame_url": "https://...",  // 最后一帧，用于下一场景
  "reference_urls": ["https://..."]
}
```

### 示例3：分镜描述优化

为获得最佳连贯性，分镜描述应包含过渡元素：

**不佳的描述**：
```
场景1：稻田全景
场景2：工人脱粒
```

**推荐的描述**：
```
场景1：阳光穿透稻田的缝隙，镜头缓缓右移
场景2：镜头继续右移，进入脱粒车间，工人正在操作机器
```

## 工作流程

### 完整流程

```
1. 剧本生成
   ↓
2. 关键元素提取
   ↓
3. 参考图生成（多角度）
   ↓
4. 分镜规划
   ↓
5. 视频生成（连贯性模式）
   ├─ 场景1生成 → 保存最后一帧
   ├─ 场景2生成（使用场景1最后一帧作为首帧） → 保存最后一帧
   └─ 场景3生成（使用场景2最后一帧作为首帧） → 保存最后一帧
   ↓
6. 质量检查
   ↓
7. 视频整合（添加转场）
   ↓
8. 输出最终视频
```

### 连贯性生成流程

```
场景N生成过程：

1. 准备输入
   └─ 文本描述
   └─ 参考图（可选）
   └─ 首帧 = 场景N-1的最后一帧（如果N>1）

2. 调用视频生成API

3. 获取结果
   ├─ 视频URL
   ├─ 最后一帧URL（保存供下一场景使用）
   └─ 其他元数据
```

## 日志说明

### 连贯性日志示例

```
================================================================================
开始生成视频片段（连贯性模式）
模型: doubao-seedance-1-5-pro-251215
首尾帧连贯性: 启用
多参考图: 禁用（模型不支持）
================================================================================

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

================================================================================
视频生成完成！共生成 3 个片段
================================================================================
```

### 日志图标说明

| 图标 | 含义 |
|------|------|
| 🔗 | 使用前一场景最后一帧作为首帧 |
| ✅ | 匹配/生成成功 |
| ⚠️ | 警告（未匹配、使用备选） |
| 📸 | 保存最后一帧 |
| ❌ | 生成失败 |

## 常见问题

### Q1: 如何关闭连贯性功能？

修改配置文件：
```json
{
  "video_consistency": {
    "enable_last_frame": false
  }
}
```

### Q2: 如何提升连贯性效果？

1. **启用连贯性**：确保 `enable_last_frame: true`
2. **优化分镜描述**：添加过渡元素（"镜头缓缓移动"）
3. **参考图风格一致**：确保所有参考图风格统一
4. **固定相机角度**：设置 `camerafixed: true`

### Q3: 连贯性会影响生成速度吗？

影响较小：
- 每个场景增加约1-2秒（保存最后一帧）
- 总体可忽略不计

### Q4: 为什么我的视频还有跳跃感？

可能原因：
1. 分镜描述中没有过渡元素
2. 参考图风格不一致
3. 相机角度变化过大
4. 场景内容差异太大

解决方法：
- 优化分镜描述
- 统一参考图风格
- 减少相机角度变化

### Q5: 如何切换到支持多参考图的模型？

修改配置文件：
```json
{
  "video_model": "doubao-seedance-1-0-lite-i2v-250428",
  "video_consistency": {
    "enable_multi_reference": true
  }
}
```

## 最佳实践

### 1. 分镜规划

✅ **推荐**：
- 包含过渡元素
- 保持相机角度连续
- 场景内容相关

❌ **避免**：
- 场景跳跃过大
- 缺少过渡元素
- 角度突变

### 2. 参考图生成

✅ **推荐**：
- 统一艺术风格
- 保持角色一致
- 多角度覆盖

❌ **避免**：
- 风格混乱
- 角色不一致
- 角度过少

### 3. 配置优化

✅ **推荐**：
- 启用连贯性
- 使用720p分辨率
- 启用音频生成

❌ **避免**：
- 禁用连贯性
- 过高分辨率（1080p）
- 关闭音频

## 技术细节

### 模型支持

| 功能 | doubao-seedance-1-5-pro-251215 | doubao-seedance-1-0-lite-i2v-250428 |
|------|-------------------------------|-------------------------------------|
| 首尾帧连贯性 | ✅ 支持 | ✅ 支持 |
| 多参考图 | ❌ 不支持 | ✅ 支持 |
| 返回最后一帧 | ✅ 支持 | ✅ 支持 |

### API 调用

```python
video_url, response, last_frame_url = client.video_generation(
    content_items=[
        # 首帧（前一场景的最后一帧）
        ImageURLContent(
            image_url=ImageURL(url=last_frame_url),
            role="first_frame"
        ),
        # 文本描述
        TextContent(text=scene_description),
        # 参考图（可选）
        ImageURLContent(
            image_url=ImageURL(url=reference_url)
        )
    ],
    return_last_frame=True,  # 请求返回最后一帧
    model="doubao-seedance-1-5-pro-251215"
)
```

## 后续优化

- [ ] 支持自定义转场效果
- [ ] 支持多段连贯性控制
- [ ] 支持连贯性质量评估
- [ ] 支持连贯性预览功能

## 相关文档

- [配置文件完整指南](./video-generation-config-guide.md)
- [参考图匹配优化说明](./reference-image-optimization.md)
- [视频生成技能文档](/skills/public/prod/video-generation/)

## 技术支持

如有问题，请：
1. 查看日志：`/app/work/logs/bypass/app.log`
2. 查看文档：`docs/` 目录
3. 检查配置：`config/video_generation_config.json`
