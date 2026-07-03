# FFmpeg Video Editor 技能文档

## 技能信息

- **技能路径**: `/skills/user/FFmpeg Video Editor`
- **技能类型**: 用户自定义技能
- **文档路径**: `docs/skills/FFmpeg_Video_Editor.md`
- **功能**: 将自然语言视频编辑请求转换为 FFmpeg 命令
- **状态**: ✅ 已测试，⏸️ 按需使用

---

## 功能概述

FFmpeg Video Editor 是一个视频编辑助手，能够将自然语言请求转换为 FFmpeg 命令。当用户要求编辑视频时，它会生成正确的 FFmpeg 命令。

---

## 支持的操作

### 1. 剪切视频 (Cut/Trim Video)

从视频中提取指定时间段的片段。

**用户可能说**:
- "cut video.mp4 from 1:21 to 1:35"
- "trim first 30 seconds"
- "extract 0:05:00 to 0:10:30"

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -ss START_TIME -to END_TIME -c copy "OUTPUT"
```

**示例**:
```bash
# 从 1:21 到 1:35
ffmpeg -y -hide_banner -i "video.mp4" -ss 00:01:21 -to 00:01:35 -c copy "video_trimmed.mp4"

# 提取前 2 分钟
ffmpeg -y -hide_banner -i "video.mp4" -ss 00:00:00 -to 00:02:00 -c copy "video_clip.mp4"
```

---

### 2. 格式转换 (Format Conversion)

在多种视频格式之间转换。

**支持的格式**:
- MP4 (最兼容)
- MKV (无损容器)
- WebM (网页优化)
- AVI
- MOV

**命令格式**:
```bash
# MP4
ffmpeg -y -hide_banner -i "INPUT" -c:v libx264 -c:a aac "OUTPUT.mp4"

# MKV
ffmpeg -y -hide_banner -i "INPUT" -c copy "OUTPUT.mkv"

# WebM
ffmpeg -y -hide_banner -i "INPUT" -c:v libvpx-vp9 -c:a libopus "OUTPUT.webm"

# AVI
ffmpeg -y -hide_banner -i "INPUT" -c:v mpeg4 -c:a mp3 "OUTPUT.avi"

# MOV
ffmpeg -y -hide_banner -i "INPUT" -c:v libx264 -c:a aac "OUTPUT.mov"
```

---

### 3. 更改宽高比 (Change Aspect Ratio)

调整视频为不同的宽高比，支持黑边填充。

**常见宽高比**:
| 比例 | 分辨率 | 用途 |
|------|--------|------|
| 16:9 | 1920x1080 | YouTube, TV |
| 4:3 | 1440x1080 | 老式电视 |
| 1:1 | 1080x1080 | Instagram 正方形 |
| 9:16 | 1080x1920 | TikTok, Reels, Stories |
| 21:9 | 2560x1080 | 超宽屏/电影 |

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -vf "scale=WIDTH:HEIGHT:force_original_aspect_ratio=decrease,pad=WIDTH:HEIGHT:(ow-iw)/2:(oh-ih)/2:black" -c:a copy "OUTPUT"
```

**示例**:
```bash
# 16:9 用于 YouTube
ffmpeg -y -hide_banner -i "video.mp4" -vf "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black" -c:a copy "video_16x9.mp4"

# 正方形用于 Instagram
ffmpeg -y -hide_banner -i "video.mp4" -vf "scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2:black" -c:a copy "video_square.mp4"

# 竖屏用于 TikTok
ffmpeg -y -hide_banner -i "video.mp4" -vf "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black" -c:a copy "video_vertical.mp4"
```

---

### 4. 更改分辨率 (Change Resolution)

调整视频到标准分辨率。

**常见分辨率**:
| 名称 | 尺寸 |
|------|------|
| 4K | 3840x2160 |
| 1080p | 1920x1080 |
| 720p | 1280x720 |
| 480p | 854x480 |
| 360p | 640x360 |

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -vf "scale=WIDTH:HEIGHT" -c:a copy "OUTPUT"
```

**示例**:
```bash
# 调整到 720p
ffmpeg -y -hide_banner -i "video.mp4" -vf "scale=1280:720" -c:a copy "video_720p.mp4"
```

---

### 5. 压缩视频 (Compress Video)

减少文件大小，使用 CRF 控制质量。

**CRF 说明**:
- 18: 高质量
- 23: 平衡（推荐）
- 28: 低质量/小文件

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -c:v libx264 -crf CRF_VALUE -preset PRESET -c:a aac -b:a BITRATE "OUTPUT"
```

**预设选项 (preset)**:
- ultrafast: 最快，压缩率低
- fast: 快速
- medium: 中等
- slow: 慢速，压缩率高
- veryslow: 最慢，压缩率最高

**示例**:
```bash
# 平衡压缩 (CRF 23)
ffmpeg -y -hide_banner -i "video.mp4" -c:v libx264 -crf 23 -preset medium -c:a aac -b:a 128k "video_compressed.mp4"

# 高压缩/小文件 (CRF 28)
ffmpeg -y -hide_banner -i "video.mp4" -c:v libx264 -crf 28 -preset fast -c:a aac -b:a 96k "video_small.mp4"

# 高质量 (CRF 18)
ffmpeg -y -hide_banner -i "video.mp4" -c:v libx264 -crf 18 -preset slow -c:a aac -b:a 192k "video_hq.mp4"
```

---

### 6. 提取音频 (Extract Audio)

从视频中提取音频轨道。

**用户可能说**:
- "extract audio as mp3"
- "get the audio from video"
- "convert to audio only"

**支持的格式**:
| 格式 | 编码器 |
|------|--------|
| mp3 | libmp3lame |
| aac | aac |
| wav | pcm_s16le |
| flac | flac |
| ogg | libvorbis |

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -vn -acodec CODEC "OUTPUT.EXTENSION"
```

**示例**:
```bash
# 提取为 MP3
ffmpeg -y -hide_banner -i "video.mp4" -vn -acodec libmp3lame "video.mp3"
```

---

### 7. 移除音频 (Remove Audio)

创建静音视频（移除音频轨道）。

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -an -c:v copy "OUTPUT"
```

**示例**:
```bash
ffmpeg -y -hide_banner -i "video.mp4" -an -c:v copy "video_silent.mp4"
```

---

### 8. 更改速度 (Change Speed)

加速或减速视频。

**速度公式**:
- 视频: `setpts = (1/speed)*PTS`
- 音频: `atempo = speed` (必须在 0.5-2.0 之间)

**命令格式**:
```bash
# 加速 (例如 2倍速)
ffmpeg -y -hide_banner -i "INPUT" -filter_complex "[0:v]setpts=0.5*PTS[v];[0:a]atempo=2.0[a]" -map "[v]" -map "[a]" "OUTPUT"

# 减速 (例如 0.5倍速 / 慢动作)
ffmpeg -y -hide_banner -i "INPUT" -filter_complex "[0:v]setpts=2.0*PTS[v];[0:a]atempo=0.5[a]" -map "[v]" -map "[a]" "OUTPUT"
```

**示例**:
```bash
# 2倍速
ffmpeg -y -hide_banner -i "video.mp4" -filter_complex "[0:v]setpts=0.5*PTS[v];[0:a]atempo=2.0[a]" -map "[v]" -map "[a]" "video_2x.mp4"

# 半速 (慢动作)
ffmpeg -y -hide_banner -i "video.mp4" -filter_complex "[0:v]setpts=2.0*PTS[v];[0:a]atempo=0.5[a]" -map "[v]" -map "[a]" "video_slowmo.mp4"
```

---

### 9. 转换为 GIF (Convert to GIF)

从视频创建动画 GIF。

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -ss START -t DURATION -vf "fps=15,scale=480:-1:flags=lanczos" -loop 0 "OUTPUT.gif"
```

**示例**:
```bash
# 从 0:10 开始的 5 秒 GIF
ffmpeg -y -hide_banner -i "video.mp4" -ss 00:00:10 -t 5 -vf "fps=15,scale=480:-1:flags=lanczos" -loop 0 "video.gif"
```

---

### 10. 旋转/翻转视频 (Rotate/Flip Video)

旋转或翻转视频方向。

**命令格式**:
```bash
# 顺时针旋转 90°
ffmpeg -y -hide_banner -i "INPUT" -vf "transpose=1" -c:a copy "OUTPUT"

# 逆时针旋转 90°
ffmpeg -y -hide_banner -i "INPUT" -vf "transpose=2" -c:a copy "OUTPUT"

# 旋转 180°
ffmpeg -y -hide_banner -i "INPUT" -vf "transpose=2,transpose=2" -c:a copy "OUTPUT"

# 水平翻转 (镜像)
ffmpeg -y -hide_banner -i "INPUT" -vf "hflip" -c:a copy "OUTPUT"

# 垂直翻转
ffmpeg -y -hide_banner -i "INPUT" -vf "vflip" -c:a copy "OUTPUT"
```

---

### 11. 提取截图/帧 (Extract Screenshot/Frame)

从视频中捕获单帧。

**用户可能说**:
- "screenshot at 1:30"
- "extract thumbnail"
- "get frame at 5 seconds"

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -ss TIMESTAMP -frames:v 1 "OUTPUT.jpg"
```

**示例**:
```bash
ffmpeg -y -hide_banner -i "video.mp4" -ss 00:01:30 -frames:v 1 "screenshot.jpg"
```

---

### 12. 添加水印/Logo (Add Watermark/Logo)

在视频上叠加图片。

**位置说明**:
| 位置 | Overlay 值 |
|------|-----------|
| 左上角 | overlay=10:10 |
| 右上角 | overlay=W-w-10:10 |
| 左下角 | overlay=10:H-h-10 |
| 右下角 | overlay=W-w-10:H-h-10 |
| 居中 | overlay=(W-w)/2:(H-h)/2 |

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "VIDEO" -i "LOGO" -filter_complex "overlay=POSITION" "OUTPUT"
```

**示例**:
```bash
# 右上角添加 logo
ffmpeg -y -hide_banner -i "video.mp4" -i "logo.png" -filter_complex "overlay=W-w-10:10" "video_watermarked.mp4"
```

---

### 13. 烧录字幕 (Burn Subtitles)

将字幕永久嵌入视频。

**命令格式**:
```bash
ffmpeg -y -hide_banner -i "INPUT" -vf "subtitles='SUBTITLE_FILE'" "OUTPUT"
```

**示例**:
```bash
ffmpeg -y -hide_banner -i "video.mp4" -vf "subtitles='subtitles.srt'" "video_subtitled.mp4"
```

---

### 14. 合并/拼接视频 (Merge/Concatenate Videos)

将多个视频连接在一起。

**步骤 1: 创建文件列表 (files.txt)**
```
file 'video1.mp4'
file 'video2.mp4'
file 'video3.mp4'
```

**步骤 2: 执行合并**
```bash
ffmpeg -y -hide_banner -f concat -safe 0 -i files.txt -c copy "merged.mp4"
```

---

## 时间格式

使用以下格式表示时间戳:

- `HH:MM:SS` → 01:30:45 (1小时30分45秒)
- `MM:SS` → 05:30 (5分30秒)
- `SS` → 90 (90秒)
- `HH:MM:SS.mmm` → 00:01:23.500 (带毫秒)

---

## 使用方式

### 在代码中使用

```python
# 加载技能
from coze_coding_utils import load_skill
load_skill("/skills/user/FFmpeg Video Editor")

# 使用技能生成命令
# 技能会自动解析自然语言并生成 FFmpeg 命令
```

### 在工作流中使用

```python
# 在节点中使用 subprocess 执行 FFmpeg 命令
import subprocess

command = 'ffmpeg -y -hide_banner -i "input.mp4" -vf "scale=1280:720" "output.mp4"'
result = subprocess.run(command, shell=True, capture_output=True)
```

---

## 测试结果

### 测试环境
- FFmpeg 版本: 6.1.1-3ubuntu5
- 测试时间: 2026-04-11
- 测试场景: 8 个核心场景

### 测试结果
- ✅ 视频剪辑 - 通过
- ✅ 格式转换 - 通过
- ✅ 分辨率调整 - 通过
- ✅ 音频提取 - 通过
- ✅ 添加水印 - 通过
- ✅ 速度调整 - 通过
- ✅ 视频压缩 - 通过
- ✅ 视频合并 - 通过

### 实际执行测试
```
✅ 创建测试视频: 成功 (44KB, 5秒, 720x480)
✅ 提取截图: 成功 (24KB)
✅ 提取音频: 成功 (80KB)
✅ 视频压缩: 成功 (44KB)
```

---

## 常见问题

### Q: 如何提高压缩速度？
A: 使用更快的 preset，如 `ultrafast` 或 `fast`

### Q: 如何保持最佳质量？
A: 使用 CRF 18 和 `preset slow` 或 `veryslow`

### Q: 如何批量处理视频？
A: 使用 shell 脚本或 Python 循环遍历文件

### Q: FFmpeg 命令中的 `-y` 参数是什么？
A: `-y` 表示覆盖输出文件而不询问

### Q: `hide_banner` 参数有什么作用？
A: 隐藏 FFmpeg 的横幅信息，使输出更简洁

---

## 参考资料

- [FFmpeg 官方文档](https://ffmpeg.org/documentation.html)
- [FFmpeg 滤镜文档](https://ffmpeg.org/ffmpeg-filters.html)
- [CRF 指南](https://trac.ffmpeg.org/wiki/Encode/H.264#crf)

---

**文档版本**: v1.0
**最后更新**: 2026-04-11
**维护者**: 项目团队
