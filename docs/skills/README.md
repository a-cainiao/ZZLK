# Skills 文档

本目录包含项目中可用的技能文档。

## 目录结构

```
docs/skills/
├── README.md                    # 本文件
├── PATH_EXPLANATION.md          # 技能路径与文档路径说明
└── FFmpeg_Video_Editor.md       # FFmpeg 视频编辑技能文档

# 技能源文件（备份）
assets/
└── ffmpeg-video-editor/         # FFmpeg Video Editor 技能源文件
    ├── SKILL.md                 # 技能原始文档
    └── _meta.json               # 技能元数据
```

## 技能说明

### 已记录技能

| 技能名称 | 文档路径 | 状态 | 说明 |
|---------|---------|------|------|
| FFmpeg Video Editor | FFmpeg_Video_Editor.md | ⏸️ 按需使用 | 视频编辑技能，支持剪辑、压缩、格式转换等 |

## 技能使用

### 方式 1: 使用系统技能

```python
from coze_coding_utils import load_skill

# 加载系统技能
load_skill("/skills/user/FFmpeg Video Editor")
```

### 方式 2: 直接使用文档

参考技能文档中的 FFmpeg 命令，直接在代码中使用：

```python
import subprocess

# 示例：压缩视频
command = 'ffmpeg -y -hide_banner -i "input.mp4" -c:v libx264 -crf 23 -preset medium -c:a aac -b:a 128k "output.mp4"'
result = subprocess.run(command, shell=True, capture_output=True)
```

## 添加新技能

当测试或发现新的可用技能时，请按照以下步骤记录：

1. 在 `docs/skills/` 目录下创建技能文档
2. 文档命名格式: `{Skill_Name}.md`
3. 使用 Markdown 格式编写文档
4. 更新 `SKILLS.md` 文件，记录技能信息
5. 在 `AGENTS.md` 中记录技能使用情况（如果已集成）

## 技能文档模板

```markdown
# {Skill_Name} 技能文档

## 技能信息
- **技能路径**: `/skills/...`
- **项目文档**: `docs/skills/{Skill_Name}.md`
- **功能**: 简短描述
- **状态**: ✅ 已使用 / ⏸️ 按需使用

## 功能概述
详细说明技能功能...

## 使用方式
示例代码...

## 测试结果
测试情况...

## 常见问题
FAQ...
```

---

**最后更新**: 2026-04-11
