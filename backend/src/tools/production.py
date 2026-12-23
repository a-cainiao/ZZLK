"""Small typed production tools, invoked through the studio task harness."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Callable
from uuid import uuid4

from agents.creative import design, revise
from agents.creative_intent import creative_instruction, creative_topic
from agents.framing import framing
from agents.local_draft import LocalDraft
from graphs.loop_graph_retry import RetryLoopState, generate_videos_in_retry_node
from graphs.nodes.common import load_prompt
from graphs.nodes.generate_ref_images_node import generate_ref_images_node
from graphs.nodes.key_elements import extract_key_elements_from_text
from graphs.nodes.outline_gen_node import outline_gen_node
from graphs.nodes.story_gen_node import write_story
from graphs.nodes.storyboard_node import storyboard_node
from graphs.state import GlobalState, StoryboardScene
from graphs.studio import Plan
from services.media_policy import media_session
from services.seedance import VideoDefaults, shot_spec
from services.video_cost import shot_quote
from services.llm import render_prompt
from services.project_media import EXPORT_SLOT, export_cut, voice_tracks
from services.shot_design import FIRST, PAIR, element_catalog, frame_decision, resolve_assets
from services.studio_assets import visual_traits
from services.asset_matching import mentioned_cards, preferred_assets
from services.studio_generation import media_capabilities
from services.studio_review import check_clip
from services.studio_edit import arrange
from services.studio_runtime import fingerprint


def _card_requirement(card: dict) -> str:
    scope = "仅在此要素入画时使用" if card.get("match_mode") == "auto" else f"适用镜头 {card['scene_indexes'] or '全部'}"
    alias = "（又称" + "、".join(card["aliases"]) + "）" if card.get("aliases") else ""
    return f"{card['name']}{alias} · {visual_traits(card)} · {scope}"


@dataclass
class Task:
    plan: Plan
    inputs: dict[str, Any]
    indexes: list[int]
    notes: list[str] = field(default_factory=list)

    def __post_init__(self):
        # Only expose creative material to writing and media tools. The original
        # plan, chat text, project parameters and authorization remain untouched.
        cfg = self.plan.settings
        prior = self.inputs.get("brief", {})
        source_ids = self.plan.source_assets or prior.get("source_assets", [])
        source_prompt = self.plan.instruction if self.plan.source_assets else prior.get("source_prompt", "")
        cards = self.inputs.get("_assets", [])
        self.sources = []
        writing = self.plan.nodes and self.plan.nodes[0] in {"brief", "outline_gen", "story_gen", "key_elements", "storyboard"}
        if source_ids and writing:
            by_id = {card["id"]: card for card in cards}
            self.sources = [by_id[i] for i in source_ids if i in by_id]
            self.inputs["_assets"] = self.sources
        elif cards and writing:
            text = "，".join((cfg.user_request, cfg.requirements, *self.inputs.get("_memory", []), self.plan.instruction))
            self.sources = mentioned_cards(text, cards, writing=True)
            # If the director has selected a costume, do not send the other
            # looks of the same person as competing instructions to the writer.
            writing_text = "，".join((text, self.inputs.get("outline_gen", ""), self.inputs.get("story_gen", "")))
            matched = mentioned_cards(writing_text, cards, writing=True)
            self.inputs["_assets"] = [c for c in cards if c.get("match_mode") != "auto"] + [
                c for c in matched if c.get("match_mode") == "auto"]
        request = cfg.user_request
        if source_ids:
            request = source_prompt or cfg.user_request
        clean = cfg.model_copy(update={
            "user_request": creative_instruction(request) or "、".join(c["name"] for c in self.sources) or "未指定主题",
            "requirements": creative_instruction(cfg.requirements),
        })
        instruction = creative_instruction(self.plan.instruction)
        if instruction == clean.user_request:
            instruction = ""
        self.plan = self.plan.model_copy(update={"settings": clean, "instruction": instruction})

    @property
    def framing(self):
        return framing(self.settings.user_request, self.settings.requirements,
                       *self.inputs.get("_memory", []), self.plan.instruction)

    @property
    def settings(self):
        return self.plan.settings

    def selected(self, key: str) -> list[dict]:
        return [row for row in self.inputs.get(key, []) if row["scene_index"] in self.indexes]

    def state(self):
        cfg = self.settings
        requirements = [f"全片共 {cfg.scene_count} 镜，总时长 {cfg.duration_seconds} 秒。"]
        if cfg.audience:
            requirements.append(f"目标观众为{cfg.audience}")
        if cfg.style:
            requirements.append(f"画面风格为{cfg.style}")
        if cfg.requirements:
            requirements.append(cfg.requirements)
        requirements.extend(self.inputs.get("_memory", []))
        creative = self.inputs.get("brief", {})
        for key in ("concept", "hook", "visual_style", "sound_design", "ending"):
            if creative.get(key) and not (key == "sound_design" and creative.get("audio_mode") != cfg.audio_mode):
                requirements.append(creative[key])
        requirements.extend(_card_requirement(card) for card in self.inputs.get("_assets", []))
        if self.sources:
            requirements.append("本次选用素材：" + "、".join(c["name"] for c in self.sources))
        if self.plan.instruction:
            requirements.append(self.plan.instruction)
        if self.framing.direction:
            requirements.append(self.framing.direction)
        if not cfg.voiceover and "asset_binding" not in self.inputs:
            requirements.append(load_prompt("studio_creative").section(cfg.audio_mode))
        return GlobalState(
            user_request=cfg.user_request,
            production_plan=dict(duration_seconds=cfg.duration_seconds, video_ratio=cfg.ratio, style=cfg.style, audience=cfg.audience,
                                 requirements=requirements),
            outline=self.inputs.get("outline_gen", ""), story=self.inputs.get("story_gen", ""),
            key_elements=self.inputs.get("key_elements", []),
            storyboard=self.selected("storyboard"), target_scene_indexes=self.indexes,
            reference_images=self.selected("generate_ref_images"),
            model_configs={} if self.plan.use_llm else {
                key: {"provider": "mock"} for key in ("outline_gen", "story_gen", "storyboard")
            },
        )


def brief(t: Task):
    source = {}
    if t.plan.source_assets:
        source = {"source_assets": t.plan.source_assets, "source_prompt": t.settings.user_request}
    elif selected := [c["id"] for c in t.sources if c.get("id")]:
        source = {"preferred_assets": selected}
    return {**t.settings.model_dump(exclude={"voiceover", "frame_mode", "frame_overrides", "music_key", "music_name", "design_sources",
                                           "video_config", "video_overrides"}),
            "user_request": creative_topic(t.settings.user_request) or t.settings.user_request,
            **source, **design(t).model_dump()}


def outline(t: Task):
    if t.plan.use_llm:
        return outline_gen_node(t.state())["outline"]
    return LocalDraft(t).outline(t.inputs["brief"])


def story(t: Task):
    if t.plan.use_llm:
        return write_story(t.state())
    return LocalDraft(t).story(t.inputs["outline_gen"])


def elements(t: Task):
    if not t.plan.use_llm:
        return LocalDraft(t).elements(t.inputs["story_gen"])
    cards = [_card_requirement(c) for c in t.inputs.get("_assets", [])]
    result = extract_key_elements_from_text(t.state(), t.inputs["story_gen"], locked_assets=cards)
    return [item.model_dump() for item in result]


def storyboard(t: Task):
    cfg = t.settings
    draft = t.inputs.get("_repair_draft")
    old = {s["scene_index"]: s for s in (draft or t.inputs.get("storyboard", []))}
    if not t.plan.use_llm:
        return LocalDraft(t).shots(t, old)

    revise_existing = bool(draft) or (bool(old) and len(t.indexes) != cfg.scene_count)
    generated = revise(t, list(old.values())) if revise_existing else storyboard_node(t.state())["storyboard"]
    rows = {s.scene_index: s for s in generated}
    if len(generated) != len(t.indexes) or set(rows) != set(t.indexes):
        raise ValueError(f"模型返回 {len(generated)} 镜，需要按选中编号 {t.indexes} 返回")
    # Actual binding versions travel per shot, independently of the writing context.
    planning_context = {_card_requirement(card) for card in t.inputs.get("_assets", [])}
    if t.sources:
        planning_context.add("本次选用素材：" + "、".join(c["name"] for c in t.sources))
    # A global hook or an ending must not become an image instruction on every shot.
    brief_data = t.inputs.get("brief", {})
    planning_context.update(brief_data.get(k) for k in ("concept", "hook", "ending", "sound_design"))
    base, extra = divmod(cfg.duration_seconds, cfg.scene_count)
    preserve_pacing = sum(shot.duration for shot in rows.values()) == cfg.duration_seconds
    layout = t.framing
    shots = []
    for i in t.indexes:
        scene = rows[i]
        if revise_existing:
            changes = scene.model_dump(exclude_unset=True)
            for key in ("description", "visual_action", "ai_visual_prompt"):
                if not changes.get(key):
                    changes.pop(key, None)
            if "description" in changes:
                for key in ("visual_action", "ai_visual_prompt"):
                    if old[i].get(key) == old[i].get("description"):
                        changes.setdefault(key, changes["description"])
            scene = StoryboardScene.model_validate({**old[i], **changes, "duration": old[i]["duration"]})
        elif not preserve_pacing:
            seconds = base + int(i <= extra)
            if scene.duration != seconds:
                t.notes.append(f"第 {i} 镜按目标时长校正为 {seconds} 秒")
                scene.duration = seconds
        scene.requirements = [r for r in scene.requirements if r not in planning_context]
        layout.check(scene)
        shots.append(scene.model_dump())
    return shots


def bind_assets(t: Task):
    elements = element_catalog(t.inputs["key_elements"])
    bindings = []
    cards = t.inputs.get("_assets", [])
    for shot in t.selected("storyboard"):
        assets = resolve_assets(shot, elements, cards, t.settings.scene_count, strict=True,
                                preferred=preferred_assets(t.inputs))
        matched = [a["name"] for a in assets if a.get("references")]
        if matched:
            t.notes.append(f"第 {shot['scene_index']} 镜复用基准图 · " + "、".join(matched))
        if not assets and elements and shot.get("element_ids") is None:
            t.notes.append(f"第 {shot['scene_index']} 镜未匹配到已提取要素，请在分镜里核对")
        bindings.append(dict(scene_index=shot["scene_index"], assets=assets))
    return bindings


def _media_context(t: Task, kind: str, mode: str, video_spec: tuple[str, str] | None = None):
    real = t.plan.real_images if kind == "image" else t.plan.real_video
    if not real:
        return media_session(mock=True, frame_mode=mode, video_spec=video_spec)
    count = len(t.indexes)
    if kind == "image" and mode == PAIR:
        count += sum(not t.inputs.get("_frames", {}).get(i, {}).get("reuse_first_url") for i in t.indexes)
    if not count or count > media_capabilities()[kind + "s"] or not t.inputs.get("_project"):
        raise ValueError("真实媒体额度不足或未启用")
    return media_session(mock=False, frame_mode=mode, approved={kind: count}, video_spec=video_spec,
                         mute=kind == "video" and t.settings.audio_mode in {"music", "silent"},
                         studio=(*t.inputs["_project"], t.settings.ratio))


def _by_frame_mode(t: Task, tool):
    plan = t.inputs.get("_frames", {})
    groups = {FIRST: [], PAIR: []}
    for shot in t.selected("storyboard"):
        i = shot["scene_index"]
        decision = plan.get(i) or frame_decision(t.settings.model_dump(), i, shot)
        groups[decision["mode"]].append(i)
    results = []
    for mode, ids in groups.items():
        if ids:
            results.extend(tool(Task(t.plan, t.inputs, ids, t.notes), mode))
    return sorted(results, key=lambda r: r["scene_index"])


def reference_frames(t: Task):
    return _by_frame_mode(t, _frames)


def _on_screen_traits(asset: dict) -> str:
    names = asset.get("script_names", [])
    label = "剧本中称为" + "、".join(names) if names else ""
    return " · ".join(filter(None, (label, visual_traits(asset))))


def _frames(t: Task, mode: str):
    state = t.state()
    elements = {e["id"]: e for e in element_catalog(state.key_elements)}
    by_index = {}
    for row in t.selected("asset_binding"):
        # Preserve who each name in the action refers to when the card is named
        # differently. Never infer left/right roles from reference image order.
        assets = []
        for asset in row["assets"]:
            if asset.get("kind") == "role":
                names = [n for key in asset.get("element_ids", []) if key in elements
                         for n in [elements[key]["name"], *elements[key]["aliases"]] if n != asset["name"]]
                if names:
                    asset = {**asset, "script_names": list(dict.fromkeys(names))}
            assets.append(asset)
        by_index[row["scene_index"]] = assets
    for scene in state.storyboard:
        first = t.inputs.get("_frames", {}).get(scene.scene_index, {}).get("reuse_first_url")
        if mode == PAIR and first:
            state.retained_first_frames[scene.scene_index] = first
            t.notes.append(f"第 {scene.scene_index} 镜复用首帧，仅补尾帧")
        assets = by_index[scene.scene_index]
        state.bound_references[scene.scene_index] = [
            dict(asset_id=a["id"], type=a.get("kind", "other"), name=a["name"] + " · " + ref["view"],
                 url="studio-reference://" + ref["key"])
            for a in assets for ref in a.get("references", [])
        ]
        state.bound_elements[scene.scene_index] = [
            {"name": a["name"], "description": _on_screen_traits(a)}
            for a in assets
        ]
    with _media_context(t, "image", mode):
        result = generate_ref_images_node(state)["reference_images"]
    return [dict(**s.model_dump(), bindings=by_index[s.scene_index]) for s in result]


def video(t: Task):
    # Real clips are checkpointed one at a time by the harness. A simulated batch
    # uses the same shot-specific model and resolution as each equivalent real call.
    result = []
    for shot in t.selected("storyboard"):
        i = shot["scene_index"]
        row = t.inputs.get("_videos", {}).get(i)
        if t.plan.real_video and (not row or row["duration"] != shot["duration"] or row["ratio"] != t.settings.ratio):
            raise ValueError(f"第 {i} 镜的付费参数与预览不一致，请重新预览")
        model, resolution = (row["model"], row["resolution"]) if row else shot_spec(t.plan, i, VideoDefaults())
        frame = t.inputs.get("_frames", {}).get(i) or frame_decision(t.settings.model_dump(), i, shot)
        spec = shot_quote(model, resolution, t.settings.ratio, shot["duration"], t.plan.pad_short_video)
        if t.plan.real_video and row["request_duration"] != spec["request_duration"]:
            raise ValueError(f"第 {i} 镜的计费时长已改变，请重新核价")
        result.extend(_video(Task(t.plan, t.inputs, [i], t.notes), frame["mode"], spec))
    return result


def _video(t: Task, mode: str, spec: dict):
    state = t.state()
    state.production_plan.resolution = spec["resolution"]
    # Use the identity version that produced each frame. Other shots and later
    # edits to the library must not change a previously approved shot's prompt.
    bindings = {row["scene_index"]: row.get("bindings", []) for row in t.selected("generate_ref_images")}
    for scene in state.storyboard:
        if spec["request_duration"] > scene.duration:
            scene.requirements.append(render_prompt(load_prompt("reference_image").section("video_hold"),
                                                   {"seconds": scene.duration, "requested": spec["request_duration"]}))
            scene.duration = spec["request_duration"]
        if not t.settings.voiceover:
            scene.dialogue_or_voiceover = ""
        if t.settings.audio_mode in {"music", "silent"}:
            scene.sfx = ""
        identities = [f"{a['name']}（{_on_screen_traits(a) or '沿用画面中的外观与数量'}）"
                      for a in bindings.get(scene.scene_index, []) if a.get("references") or a.get("character_id")
                      or re.fullmatch(r"[a-f0-9]{32}", a["id"])]
        if identities:
            scene.requirements.append(render_prompt(load_prompt("reference_image").section("video_continuity"),
                                                    {"identities": "、".join(identities)}))
    if mode == FIRST:
        for ref in state.reference_images:
            ref.last_frame_url = None
            ref.reference_urls = [ref.first_frame_url] if ref.first_frame_url else []
    with _media_context(t, "video", mode, (spec["model"], spec["resolution"])):
        results = generate_videos_in_retry_node(RetryLoopState(
            storyboard=state.storyboard, reference_images=state.reference_images,
            target_scene_indexes=t.indexes, production_plan=state.production_plan
        ))
    return [dict(s.model_dump(), duration=spec["duration"], source_duration=spec["request_duration"],
                 source="generated" if t.plan.real_video else "mock", frame_mode=mode, video_spec=spec,
                 **({"sha256": s.generation_metadata["sha256"]} if s.generation_metadata.get("sha256") else {}),
                 asset_versions=[{"name": a["name"], "id": a["id"], "version": a.get("version")}
                                 for a in bindings.get(s.scene_index, [])])
            for s in results["video_segments"]]


def quality(t: Task):
    by_index = {s["scene_index"]: s for s in t.selected("video_generation")}
    for shot in t.selected("storyboard"):
        segment = by_index.get(shot["scene_index"])
        if not segment or not segment["video_url"] or segment["duration"] != shot["duration"]:
            raise ValueError(f"第 {shot['scene_index']} 镜缺少片段或时长不一致，已暂停合成")
    return [check_clip(*t.inputs.get("_project", (None, None)), by_index[i], t.settings.ratio,
                       cuts=t.inputs.get("_cuts", [])) for i in t.indexes]


def voiceover(t: Task):
    result = []
    if not t.settings.voiceover:
        t.notes.append({"music": "仅背景音乐", "source": "保留原声", "silent": "静音"}[t.settings.audio_mode] + " · 跳过旁白合成")
    for scene in t.selected("storyboard"):
        i = scene["scene_index"]
        text = scene["dialogue_or_voiceover"] if t.settings.voiceover else ""
        if text and len(text) > 5 * scene["duration"]:
            t.notes.append(f"第 {i} 镜旁白偏长，建议缩短文案")
        result.append(dict(scene_index=i, version_id=uuid4().hex, text=text, duration=scene["duration"], audio_mode=t.settings.audio_mode,
                           direction=t.plan.instruction, audio_url=f"mock://voice/{uuid4().hex}" if text else ""))
    if t.plan.local_speech and any(r["text"].strip() for r in result):
        if "_voice_limits" in t.inputs:
            voice_tracks(*t.inputs["_project"], result, limits=t.inputs["_voice_limits"])
        else:
            voice_tracks(*t.inputs["_project"], result)
        if t.inputs.get("_selected_voice"):
            for row in result:
                if row["audio_url"].startswith("studio-speech://"):
                    row["source"] = "audition"
        t.notes.append("已生成本地 WAV，可在分镜与时间线中试听")
    return result


def subtitles(t: Task):
    result = []
    start = 0
    voice = {s["scene_index"]: s for s in t.selected("voiceover")}
    for scene in t.inputs["storyboard"]:
        end = start + scene["duration"]
        i = scene["scene_index"]
        if i in t.indexes:
            result.append(dict(scene_index=i, start=start, end=end, text=scene.get("caption") or voice[i]["text"]))
        start = end
    return result


def timeline(t: Task):
    items = t.inputs
    tracks = []
    ids = (sorted({r["scene_index"] for r in items["_edit"]["cuts"]}) if items.get("_edit")
           else list(range(1, t.settings.scene_count + 1)))
    gaps = set(items.get("_manifest_gaps", []))
    columns = [{r["scene_index"]: r for r in items.get(k, [])} for k in
               ("video_generation", "voiceover", "subtitles", "quality_check")]
    for i in ids:
        if i in gaps:
            voice, subtitle = columns[1][i], columns[2][i]
            tracks.append({**subtitle, "clip": f"mock://missing/{i}", "source": "missing", "clip_in": 0,
                           "file_status": "missing", "visual_check": "缺原片，未审片", "audio": voice["audio_url"],
                           "voice_version": voice.get("version_id"), "voice_source": voice.get("source"), "narration": voice["text"],
                           "voice_approval": items.get("_voices", {}).get(str(i))})
            continue
        if not all(i in column for column in columns):
            raise ValueError(f"第 {i} 镜声画记录不完整")
        clip, voice, subtitle, report = (column[i] for column in columns)
        if not report["passed"]:
            raise ValueError(f"第 {i} 镜未通过片段检查")
        tracks.append({**subtitle, "clip": clip["video_url"], "audio": voice["audio_url"],
                       "version_id": clip.get("version_id"), "source": clip.get("source", "unknown"),
                       "clip_hash": report.get("sha256"), "file_status": report.get("file_status", "unchecked"),
                       "visual_check": report.get("visual_check", "未检查画面"),
                       "warnings": report.get("warnings", []), "voice_version": voice.get("version_id"),
                       "voice_source": voice.get("source"),
                       "voice_approval": items.get("_voices", {}).get(str(i)),
                       "clip_in": clip.get("clip_in", 0), "narration": voice["text"]})
    if not items.get("_edit") and tracks[-1]["end"] != t.settings.duration_seconds:
        raise ValueError("时间线与目标时长不符")
    return arrange(tracks, items.get("_edit"), items.get("video_generation", []))


def integrate(t: Task):
    if t.plan.export_mode != "mock":
        if t.plan.goal and t.plan.goal.require_voice_review:
            spoken = [track for track in t.inputs["timeline"] if track.get("narration", "").strip()]
            if not spoken or any((track.get("voice_approval") or {}).get("verdict") != "approved"
                                 or track["voice_approval"].get("version_id") != track.get("voice_version")
                                 for track in spoken):
                raise ValueError("时间线存在未定版旁白，已停止导出，请确认本次采用的试听版本")
        root, project = t.inputs["_project"]
        if not EXPORT_SLOT.acquire(blocking=False):
            raise ValueError("已有本地导出正在运行，请稍后继续")
        try:
            state = dict(id=project, outputs=t.inputs, settings=t.settings.model_dump(), edit_decision=t.inputs.get("_edit"))
            return export_cut(root, state, narration=t.plan.export_mode == "narration",
                              resolution=t.plan.export_resolution, enhance=t.plan.export_enhance)
        except RuntimeError as exc:
            raise ValueError(str(exc)) from exc
        finally:
            EXPORT_SLOT.release()
    return dict(simulated=True, format="剪辑清单", duration=t.inputs["timeline"][-1]["end"], audio_mode=t.settings.audio_mode,
                missing_shots=sorted({r["scene_index"] for r in t.inputs["timeline"] if r.get("source") == "missing"}),
                timeline_hash=fingerprint(t.inputs["timeline"]), mix=(t.inputs.get("_edit") or {}).get("mix"),
                tracks=t.inputs["timeline"], ratio=t.settings.ratio)


def archive(t: Task):
    delivery = t.inputs["video_integration"]
    report = dict(status="manifest" if delivery["simulated"] else delivery.get("review", {}).get("verdict", "unchecked"),
                  file_checked=not delivery["simulated"] and bool(delivery.get("sha256")),
                  timeline_hash=delivery.get("timeline_hash"), sha256=delivery.get("sha256"),
                  shots=[dict(scene_index=r["scene_index"], version_id=r.get("version_id"),
                              visual_check=r.get("visual_check"), file_status=r.get("file_status"),
                              voice_version=r.get("voice_version")) for r in delivery.get("tracks", [])])
    return dict(simulated=t.inputs["video_integration"]["simulated"], title=t.settings.user_request, delivery=t.inputs["video_integration"],
                storyboard=t.inputs["storyboard"], assets=t.inputs.get("asset_binding", []), acceptance=report)


TOOLS: dict[str, Callable[[Task], Any]] = {
    "brief": brief, "outline_gen": outline, "story_gen": story, "key_elements": elements,
    "storyboard": storyboard, "asset_binding": bind_assets, "generate_ref_images": reference_frames,
    "video_generation": video, "quality_check": quality, "voiceover": voiceover,
    "subtitles": subtitles, "timeline": timeline, "video_integration": integrate, "asset_management": archive,
}
