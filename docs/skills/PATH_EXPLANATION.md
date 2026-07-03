# 技能路径说明

## 路径类型说明

在项目中，有两种不同的路径，用途各不相同：

### 1. 技能路径 (Skill Path)
- **用途**: 在代码中加载技能时使用
- **格式**: `/skills/...`
- **示例**: `/skills/user/FFmpeg Video Editor`
- **使用场景**:
  ```python
  from coze_coding_utils import load_skill
  load_skill("/skills/user/FFmpeg Video Editor")
  ```

### 2. 文档路径 (Document Path)
- **用途**: 在项目中查阅技能文档时使用
- **格式**: 相对路径或绝对路径
- **示例**: `docs/skills/FFmpeg_Video_Editor.md`
- **使用场景**:
  ```bash
  # 查看文档
  cat docs/skills/FFmpeg_Video_Editor.md

  # 或在代码中引用
  with open("docs/skills/FFmpeg_Video_Editor.md", "r") as f:
      content = f.read()
  ```

## 路径对比

| 类型 | 路径示例 | 用途 | 使用位置 |
|------|---------|------|---------|
| 技能路径 | `/skills/user/FFmpeg Video Editor` | 加载技能 | Python 代码 (`load_skill()`) |
| 文档路径 | `docs/skills/FFmpeg_Video_Editor.md` | 查阅文档 | 文档、注释、说明 |

## FFmpeg Video Editor 示例

### 技能信息
```yaml
技能路径: /skills/user/FFmpeg Video Editor  # 用于 load_skill()
文档路径: docs/skills/FFmpeg_Video_Editor.md  # 用于查阅
```

### 使用方式

#### 方式 1: 加载技能（使用技能路径）
```python
from coze_coding_utils import load_skill

# 使用技能路径加载
load_skill("/skills/user/FFmpeg Video Editor")

# 然后使用技能的功能
```

#### 方式 2: 查阅文档（使用文档路径）
```bash
# 使用文档路径查看文档
cat docs/skills/FFmpeg_Video_Editor.md
```

#### 方式 3: 直接使用命令（不依赖技能路径）
```python
import subprocess

# 直接使用文档中的 FFmpeg 命令
command = 'ffmpeg -y -hide_banner -i "input.mp4" -vf "scale=1280:720" "output.mp4"'
result = subprocess.run(command, shell=True)
```

## 常见误解

### ❌ 错误理解
- 认为"技能路径"应该改成"文档路径"
- 混淆技能加载和文档查阅的用途

### ✅ 正确理解
- 技能路径：系统中的技能位置，用于加载技能
- 文档路径：项目中的文档位置，用于查阅文档
- 两者用途不同，都需要保留

## 项目实践

在 SKILLS.md 中同时记录两个路径：

```markdown
### FFmpeg Video Editor
- **技能路径**: `/skills/user/FFmpeg Video Editor` (系统路径)
- **项目文档**: `docs/skills/FFmpeg_Video_Editor.md`
- **功能**: ...
```

这样做的好处：
1. 清晰区分技能和文档
2. 方便开发时查阅
3. 便于维护和更新

---

**最后更新**: 2026-04-11
