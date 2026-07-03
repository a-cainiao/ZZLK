# 可用技能列表

本项目集成了以下技能，可根据需要加载使用：

## 已加载技能

### 1. 大语言模型 (LLM)
- **技能路径**: `/skills/public/prod/llm`
- **功能**: 文本生成、对话交互、意图识别、多模态能力
- **用途**: 剧本生成、分镜规划、质量评估、关键元素提取
- **状态**: ✅ 已使用

### 2. 图片生成 (Image Generation)
- **技能路径**: `/skills/public/prod/image-generation`
- **功能**: 生成高质量图片（2K/4K分辨率）
- **用途**: 参考图生成（多角度）
- **状态**: ✅ 已使用

### 3. 视频生成 (Video Generation)
- **技能路径**: `/skills/public/prod/video-generation`
- **功能**: 生成高质量视频（480p/720p分辨率）
- **用途**: 视频片段生成
- **状态**: ✅ 已使用

### 4. 视频编辑 (Video Edit)
- **技能路径**: 内置技能
- **功能**: 视频剪辑、转场、字幕添加
- **用途**: 视频整合
- **状态**: ✅ 已使用

### 5. 对象存储 (Storage)
- **技能路径**: `/skills/public/prod/storage`
- **功能**: S3兼容对象存储
- **用途**: 素材库管理、文件上传下载
- **状态**: ✅ 已使用

## 可用技能（按需加载）

### 6. FFmpeg Video Editor
- **技能路径**: `/skills/user/FFmpeg Video Editor` (系统路径)
- **项目文档**: `docs/skills/FFmpeg_Video_Editor.md`
- **技能文件**: `assets/ffmpeg-video-editor/` (v1.0.0)
- **下载URL**: `assets/ffmpeg-video-editor-1.0.0.zip`
- **功能**: 将自然语言转换为FFmpeg命令
- **支持操作**:
  - 视频剪辑（Cut/Trim）
  - 格式转换（MP4, MKV, WebM, AVI, MOV等）
  - 分辨率调整（4K, 1080p, 720p, 480p等）
  - 视频压缩（CRF算法）
  - 音频提取/删除
  - 速度调整（加速/减速）
  - 水印添加
  - 缩略图生成
  - 视频合并
  - 旋转/翻转
- **使用方式**:
  ```python
  from coze_coding_utils import load_skill
  load_skill("/skills/user/FFmpeg Video Editor")
  ```
  或直接使用文档中的 FFmpeg 命令
- **状态**: ⏸️ 已测试，暂未使用
- **测试结果**: ✅ 所有功能测试通过
- **适用场景**: 视频优化、格式转换、批量处理

### 7. 其他技能
- **音频 (Audio)**: TTS/ASR功能
- **嵌入 (Embedding)**: 文本/图片/视频向量化
- **网络搜索 (Web Search)**: 实时信息检索
- **知识库 (Knowledge)**: 文档导入、向量化存储
- **文档生成 (Document Generation)**: PDF/DOCX/XLSX生成
- **PPT生成 (PPTX Generation)**: 幻灯片生成

---

## 技能使用规范

### 加载技能
```python
# 按需加载技能
load_skill("/skills/user/FFmpeg Video Editor")
```

### 使用技能
1. 根据技能文档中的说明实现功能
2. 遵循技能的API规范
3. 处理异常和错误情况
4. 记录日志便于调试

### 技能集成建议
- 优先使用已加载的技能
- 新增技能需评估必要性
- 遵循项目架构规范
- 保持代码简洁可维护

---

## 更新日志

### 2026-04-11
- ✅ 添加 FFmpeg Video Editor 技能到可用技能列表
- ✅ 创建技能文档 (`docs/skills/FFmpeg_Video_Editor.md`)
- ✅ 下载技能文件到项目 (`assets/ffmpeg-video-editor/`, v1.0.0)
- ✅ 完成技能功能测试（8个核心场景）
- ✅ 验证 FFmpeg 环境可用（版本 6.1.1）
- ⏸️ 技能暂未集成到工作流中，按需使用
- ✅ 文档已保存到项目 `docs/skills/` 目录

---

**文档版本**: v1.0
**最后更新**: 2026-04-11
