"""Read-only director tools and deterministic production checks for the current revision."""
from __future__ import annotations

import re

from graphs.studio import BY_ID
from services.shot_design import coverage_warnings


def memory_command(message: str, memory: list[str]) -> str | None:
    message = message.strip()
    if re.fullmatch(r"(?:查看|列出|显示)?(?:项目|导演)?记忆[。？?]?", message):
        return "\n".join(f"{i}. {note}" for i, note in enumerate(memory, 1)) or "当前项目还没有记忆。可以说“记住：画面以暖色为主”。"
    forget = re.fullmatch(r"(?:忘记|移除|删除)(?:第)?\s*(\d{1,3})\s*(?:条)?(?:项目)?记忆[。]?", message)
    if forget:
        i = int(forget[1])
        if i < 1 or i > len(memory):
            return "没有该条项目记忆。"
        memory.pop(i - 1)
        return f"已移除第 {i} 条项目记忆。原版本可在历史中查看。"
    remember = re.fullmatch(r"(?:请|帮我)?(?:记住|记下|添加记忆)[：:，,\s]*(.+)", message, re.S)
    if not remember:
        return None
    note = remember[1].strip()
    if not note or len(note) > 300:
        return "请将单条项目记忆控制在 1 到 300 字。"
    if note in memory:
        return "这条记忆已保存在当前项目。"
    if len(memory) >= 20:
        return "当前项目已有 20 条记忆。请先移除不再需要的条目。"
    memory.append(note)
    return f"已保存为第 {len(memory)} 条项目记忆，后续创作会带上这条要求。已完成的步骤保持不变。"


def assess(state: dict) -> dict:
    """Report observable constraints only. No claims about image or video aesthetics."""
    valid = state["valid"]
    outputs = state["outputs"]
    count = state["settings"]["scene_count"]
    warnings = coverage_warnings(state)
    if valid.get("storyboard"):
        for row in outputs["storyboard"]:
            i = row["scene_index"]
            if i not in valid["storyboard"]:
                continue
            if not row.get("description", "").strip():
                warnings.append(f"第 {i} 镜缺少画面描述")
            if state["settings"]["voiceover"] and len(row.get("dialogue_or_voiceover", "")) > row["duration"] * 5:
                warnings.append(f"第 {i} 镜旁白偏长，建议缩短或延长镜头")
            if len(row.get("caption", "")) > row["duration"] * 7:
                warnings.append(f"第 {i} 镜字幕偏长，建议精简")
    local = [s["scene_index"] for s in outputs.get("video_generation", [])
             if s["scene_index"] in valid.get("video_generation", []) and s["video_url"].startswith("studio-clip://")]
    actual = bool(valid.get("video_integration") and outputs["video_integration"].get("video_key"))
    pending = [key for key, step in BY_ID.items()
               if len(valid.get(key, [])) != (count if step.scope == "scene" else 1)]
    run = state.get("run")
    if run and run["status"] in {"failed", "paused"}:
        advice = "处理失败的步骤后继续剩余任务。" if run["status"] == "failed" else "可从暂停点继续。"
    elif actual:
        advice = "已导出 MP4，可在镜头素材中下载。"
    elif (len(valid.get("storyboard", [])) == count and state["settings"].get("audio_mode") == "music"
          and not state["settings"].get("music_key")):
        advice = "已跳过旁白。导出 MP4 前，请在「镜头素材」导入背景音乐。"
    elif len(local) == count:
        advice = "已有全部原片，可以说“用已有片段导出 MP4”。"
    elif valid.get("video_integration"):
        advice = "已完成模拟剪辑清单。导出 MP4 还需补齐实际片段。"
    elif pending:
        advice = "下一步可检查" + BY_ID[pending[0]].label + "。"
    else:
        advice = "可继续调整镜头。"
    return dict(warnings=warnings[:12], total_warnings=len(warnings), advice=advice, local_clips=local,
                pending=pending)


def director_read(tool: str, context: dict) -> object:
    """Allowlist of bounded read tools. Project IDs, raw URLs and file paths are excluded."""
    if tool in {"outline_gen", "story_gen"}:
        if tool not in context["completed"]:
            return "暂无有效内容"
        return str(context["outputs"].get(tool, ""))[:12000]
    if tool == "review":
        return context.get("review", {})
    if tool == "asset_library":
        return {
            "available": [
                dict(name=c["name"], kind=c["kind"], aliases=c.get("aliases", []), version=c["version"],
                     look=c.get("look", ""), views=[r["view"] for r in c["references"]],
                     match_mode=c.get("match_mode", "fixed"), scene_indexes=c["scene_indexes"])
                for c in context.get("_cards", []) if c["locked"]
            ],
            "requirements": [{key: row[key] for key in ("name", "kind", "status", "scene_indexes", "suggested_views")}
                             for row in context.get("asset_plan", [])[:80]],
        }
    if tool == "recent_runs":
        return [{k: row.get(k) for k in ("node", "scope", "status", "duration_ms")}
                for row in context.get("logs", [])[-15:]]
    if tool == "storyboard":
        return [{k: (v[:600] if isinstance(v, str) else v) for k, v in row.items()
                 if k in ("scene_index", "title", "description", "duration", "dialogue_or_voiceover",
                          "camera_movement", "caption", "shot_type")} for row in context.get("storyboard", [])]
    raise ValueError("不可用的导演查询工具")
