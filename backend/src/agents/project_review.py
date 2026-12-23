"""Read-only director tools and deterministic production checks for the current revision."""
from __future__ import annotations

import re

from agents import footage_review
from agents.shot_scope import normalize, scene_indexes
from graphs.studio import BY_ID
from services.shot_design import coverage_warnings
from services.project_media import SPEECH_RATE, SELECTED_VOICES, audition_frames, missing_speech, music_issue, voice_capacities
from services.studio_choices import clip_matches, intact_clip
from services.studio_edit import film_shots, inspection_ranges, review_covers, stale_references
from services.studio_review import narration_review, voice_overruns


# Only a direct instruction about making media is a production constraint.
# A visual note such as "不要出现地图" must not disable image generation.
_MEDIA = (r"(?:(?:重新|自动|额外|真实|付费|再次|再|继续|调用|任何|制作|生成|绘制|请求|新的?)*"
          r"(?:视频生成|图片生成|视频片段|参考图片?|参考帧|首尾帧|首帧|生图|出图|图片|图像|"
          r"视频|短片|生视频|重拍|补拍|图(?!案|标|形|层|片|像))(?!中|里|上))")
_NEGATION = r"(?:禁止|不要|不许|不允许|不再|无需|不用|避免|不能|不需要|不得|跳过|别|不)"
_BAN = re.compile(_NEGATION +
                  rf"(?P<media>{_MEDIA}(?:(?:、|与|和|及|或|以及){_MEDIA})*)")


def memory_bans(note):
    """Resolve explicit project opt-outs, including notes saved before structured scopes."""
    keys = set()
    for match in _BAN.finditer(normalize(note)):
        if re.search("图|帧", match["media"]):
            keys.add("generate_ref_images")
        if re.search("视频|短片|重拍|补拍", match["media"]):
            keys.add("video_generation")
    return sorted(keys)


def memory_conflicts(state, scopes):
    """Check actual new work, so valid imported assets can still be reused."""
    if not {"video_generation", "generate_ref_images"}.intersection(scopes):
        return []
    errors = []
    for number, note in enumerate(state.get("memory", []), 1):
        meta = state.get("memory_context", {}).get(note, {})
        for step in memory_bans(note):
            assigned = scopes.get(step, [])
            ids = sorted(set(assigned).intersection(meta.get("scene_indexes") or assigned))
            if ids:
                target = ("本项目生成" + ("素材短片" if step == "video_generation" else "素材基准图")
                          if ids == [0] else "第 " + "、".join(map(str, ids)) + " 镜生成" + BY_ID[step].label)
                errors.append(f"第 {number} 条项目记忆禁止为{target}。"
                              "请缩小范围、采用现有素材，或在项目记忆中移除这条限制后重新预览")
    return errors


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


def update_memory(state, message):
    """Preserve the string-list contract, with explicit, revisioned scope metadata."""
    memory = state["memory"]
    before = set(memory)
    reply = memory_command(message, memory)
    if reply is None or before == set(memory):
        return reply
    run = state.get("run")
    if run and run["status"] in {"paused", "failed"} and run["pending"]:
        run["edited"] = True
    meta = state.setdefault("memory_context", {})
    for removed in before - set(memory):
        meta.pop(removed, None)
    for note in set(memory) - before:
        # A leading scope followed by a delimiter or a prohibition is explicit.
        # Descriptive mentions of another shot do not change the scope.
        prefix = re.match(r"^(?:仅|只限)?(第[\d第、,，到至和及~-]+(?:个)?(?:镜头?|分镜))"
                          rf"(?:[：:，,]|(?={_NEGATION}))", normalize(note))
        ids = scene_indexes(prefix[1]) if prefix else []
        if any(not 1 <= i <= state["settings"]["scene_count"] for i in ids):
            raise ValueError("记忆中指定的镜号超出了当前分镜范围")
        bans = memory_bans(note)
        meta[note] = dict(scene_indexes=ids, revision=state["revision"] + 1, source="user", forbidden=bans)
        if bans:
            target = "第 " + "、".join(map(str, ids)) + " 镜" if ids else "全片"
            return f"已记住{target}禁止生成" + "、".join(BY_ID[key].label for key in bans) + "。已完成的结果保留，继续前会重新核对。"
        if ids:
            return "已记下第 " + "、".join(map(str, ids)) + " 镜的创作要求，其他镜头单独调试时不会带入。"
    return reply


def task_observation(state):
    """Return bounded observations only. No media locations or provider receipts."""
    task = state.get("director_task")
    if not task:
        return {}
    return dict(objective=task["objective"][:600], label=task["label"], status=task["status"],
                detail=task["detail"][:500], replans=task["replans"], forbidden=task["forbidden"],
                checks=task["checks"], pending=(state.get("run") or {}).get("pending", []),
                findings=[{k: r[k] for k in ("node", "scope", "action", "resolved") if k in r}
                          for r in task["findings"][-8:]])


def media_observation(state, root=None):
    """Distinguish valid local media, placeholders, file checks and human review."""
    out, valid = state["outputs"], state["valid"]
    def selected(key):
        return {r["scene_index"]: r for r in out.get(key, []) if r["scene_index"] in valid.get(key, [])}
    clips, reports = (selected(k) for k in ("video_generation", "quality_check"))
    ids = film_shots(state)
    local = [i for i, row in clips.items() if intact_clip(root, state["id"], row)]
    unavailable_clips = [i for i, row in clips.items() if i not in local and row["video_url"].startswith("studio-clip://")]
    cuts = (state.get("edit_decision") or {}).get("cuts", [])
    approved = {i for i in local if review_covers(clips[i], cuts)}
    unavailable = missing_speech(root, state)
    spoken, pending = narration_review(state) if state["settings"].get("voiceover") else ([], [])
    pending = sorted(set(pending) | set(spoken).intersection(unavailable))
    confirmed = [i for i in spoken if i not in pending]
    return dict(
        scenes=ids, cuts=len((state.get("edit_decision") or {}).get("cuts", [])) or len(ids),
        missing=[i for i in ids if i not in local], local_clips=local, unavailable_clips=unavailable_clips,
        failed=[i for i in ids if reports.get(i, {}).get("file_status") == "failed"],
        approved=[i for i in ids if i in approved],
        repetition=footage_review.inspect(state, root, clips, local),
        review_ranges={i: inspection_ranges(clips[i], cuts) for i in local},
        outdated_reviews=[i for i in local if i not in approved and clips[i].get("review", {}).get("verdict") == "approved"],
        rejected=[i for i in ids if clips.get(i, {}).get("review", {}).get("verdict") == "rejected"],
        missing_speech=unavailable, music_issue=music_issue(state, root, polling=True),
        narration_approved=confirmed, narration_pending=pending, voice_overruns=voice_overruns(state, confirmed),
        recorded=[r["scene_index"] for r in out.get("voiceover", []) if r.get("source") in SELECTED_VOICES
                  and r["scene_index"] in spoken and r["scene_index"] in valid.get("voiceover", [])],
        candidates=len(state.get("asset_clips", [])), stale_references=stale_references(state),
    )


def assess(state: dict, root=None, *, media=None) -> dict:
    """Report observable constraints only. No claims about image or video aesthetics."""
    valid = state["valid"]
    outputs = state["outputs"]
    count = state["settings"]["scene_count"]
    warnings = coverage_warnings(state)
    capacities = voice_capacities((state.get("edit_decision") or {}).get("cuts", ()))
    recording_limits = {}
    if valid.get("storyboard"):
        for row in outputs["storyboard"]:
            i = row["scene_index"]
            if i not in valid["storyboard"]:
                continue
            if not row.get("description", "").strip():
                warnings.append(f"第 {i} 镜缺少画面描述")
            seconds = round(capacities[i] / SPEECH_RATE, 3) if i in capacities else row["duration"]
            if state["settings"]["voiceover"]:
                recording_limits[i] = round(audition_frames(row, capacities.get(i)) / SPEECH_RATE, 3)
            if state["settings"]["voiceover"] and len(row.get("dialogue_or_voiceover", "")) > seconds * 5:
                warnings.append(f"第 {i} 镜旁白偏长，建议缩短或延长镜头")
            if len(row.get("caption", "")) > seconds * 7:
                warnings.append(f"第 {i} 镜字幕偏长，建议精简")
    media = media or media_observation(state, root)
    local = media["local_clips"]
    if (reuse := media.get("repetition")) and reuse["items"]:
        warnings.insert(0, f"剪辑中有 {reuse['seconds']:g} 秒重复用片，可在剪辑台核对原片区间")
    if stale := media["stale_references"]:
        warnings.insert(0, "第 " + "、".join(map(str, stale)) + " 镜已换片，剪辑仍引用旧版。可说“同步剪辑引用”")
    if overruns := media.get("voice_overruns"):
        warnings.insert(0, "第 " + "、".join(map(str, overruns)) + " 镜定版旁白超出剪辑时长。可说“按定版旁白调整剪辑”")
    for i in media["failed"]:
        warnings.append(f"第 {i} 镜文件检查失败，请更换原片或重新检查")
    for i in media.get("unavailable_clips", []):
        warnings.append(f"第 {i} 镜原片缺失或内容变化，可在「历史」检查工程文件并补回原件")
    for i in media["rejected"]:
        warnings.append(f"第 {i} 镜已退回，请检查审片意见")
    for i in media["outdated_reviews"]:
        if i in media["scenes"]:
            warnings.append(f"第 {i} 镜剪辑区间超出上次人工通过的范围，请重新审片")
    for i in media["missing_speech"]:
        warnings.append(f"第 {i} 镜试听文件缺失或内容变化，可补回原件或重新配音并确认")
    if media.get("music_issue") and state["settings"].get("music_key"):
        warnings.append(media["music_issue"])
    for row in outputs.get("quality_check", []):
        i = row["scene_index"]
        if i in valid.get("quality_check", []) and i in media["scenes"] and i not in media["failed"]:
            warnings.extend(f"第 {i} 镜 · {s}" for s in row.get("warnings", []))
    actual = bool(valid.get("video_integration") and outputs["video_integration"].get("video_key"))
    pending = [key for key, step in BY_ID.items()
               if len(valid.get(key, [])) != (count if step.scope == "scene" else 1)]
    run = state.get("run")
    task = state.get("director_task") or {}
    if task.get("status") in {"waiting_input", "reconcile"}:
        advice = task["detail"]
    elif run and run["status"] in {"failed", "paused"}:
        advice = "处理失败的步骤后继续剩余任务。" if run["status"] == "failed" else "可从暂停点继续。"
    elif actual and outputs["video_integration"].get("review", {}).get("verdict") == "rejected":
        advice = "成片已退回，请在镜头素材查看意见并调整剪辑。"
    elif media["failed"] or media["rejected"]:
        advice = "请先在镜头素材中处理文件检查或人工审片意见。"
    elif actual:
        advice = "已导出 MP4，可在镜头素材中下载。"
    elif (len(valid.get("storyboard", [])) == count and state["settings"].get("audio_mode") == "music"
          and not state["settings"].get("music_key")):
        advice = "已跳过旁白。导出 MP4 前，请在「镜头素材」导入背景音乐。"
    elif media.get("music_issue"):
        advice = media["music_issue"]
    elif media.get("voice_overruns"):
        advice = "定版旁白超出片段时长，可说“按定版旁白调整剪辑”。"
    elif not media["missing"]:
        advice = "已有全部原片，可以说“用已有片段导出 MP4”。"
    elif valid.get("video_integration"):
        advice = "已完成模拟剪辑清单。导出 MP4 还需补齐实际片段。"
    elif pending:
        advice = "下一步可检查" + BY_ID[pending[0]].label + "。"
    else:
        advice = "可继续调整镜头。"
    return dict(warnings=warnings[:12], total_warnings=len(warnings), advice=advice, local_clips=local,
                pending=pending, missing_speech=media["missing_speech"], music_issue=media.get("music_issue", ""),
                unavailable_clips=media.get("unavailable_clips", []),
                clip_matches=clip_matches(root, state),
                review_ranges=media["review_ranges"], outdated_reviews=media["outdated_reviews"],
                recording_limits=recording_limits, narration_pending=media["narration_pending"],
                voice_overruns=media.get("voice_overruns", []),
                stale_references=media["stale_references"], repetition=media.get("repetition"))


def director_read(tool: str, context: dict) -> object:
    """Allowlist of bounded read tools. Project IDs, raw URLs and file paths are excluded."""
    if tool in {"outline_gen", "story_gen"}:
        if tool not in context["completed"]:
            return "暂无有效内容"
        return str(context["outputs"].get(tool, ""))[:12000]
    if tool == "review":
        return context.get("review", {})
    if tool in {"director_task", "media_status"}:
        return context.get(tool, {})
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
