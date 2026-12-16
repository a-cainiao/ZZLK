"""Structured creative direction and an optional, read-only storyboard critic."""
from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict, Field

from agents.local_draft import LocalDraft
from graphs.nodes.common import load_prompt
from graphs.state import StoryboardScene
from services.llm import get_llm_service, render_prompt
from services.shot_design import element_catalog


class CreativeBrief(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_min_length=1, str_max_length=800)
    concept: str
    hook: str
    visual_style: str
    sound_design: str
    ending: str


class Verdict(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    accepted: bool = Field(strict=True)
    feedback: str = Field(min_length=1, max_length=400)


def _consult(section, task, data, schema):
    prompt = load_prompt("studio_creative")
    context = {
        "settings": task.settings.model_dump(exclude={"music_key", "music_name", "design_sources", "video_config", "video_overrides"}),
        "memory": task.inputs.get("_memory", []),
        "key_elements": element_catalog(task.inputs.get("key_elements", [])),
        "assets": [{k: asset.get(k) for k in ("name", "aliases", "kind", "look", "description", "variations", "scene_indexes", "match_mode")}
                   for asset in task.inputs.get("_assets", [])],
        "selected_assets": [c["name"] for c in task.sources],
        **data,
    }
    return get_llm_service().invoke_model(
        system_prompt=prompt.section(section),
        user_prompt=render_prompt(prompt.user, {
            "project": json.dumps(context, ensure_ascii=False), "instruction": task.plan.instruction,
        }),
        purpose=f"studio_{section}", schema=schema,
    )


def design(task) -> CreativeBrief:
    if task.plan.use_llm:
        return _consult("brief", task, {}, CreativeBrief)
    cfg = task.settings
    draft = LocalDraft(task)
    music = ("仅背景音乐，选轻快的器乐曲。并步踩重拍，旋律上行时回旋，最后一个重拍定住。"
             if draft.kind == "dance" and not draft.authored and cfg.scene_count == 3
             else "仅背景音乐，按动作节奏剪辑，后期导入音乐替换原声。")
    return CreativeBrief(
        concept=draft.concept,
        hook=draft.beats[0].action + "。",
        visual_style=draft.visual,
        sound_design={"narration": "以环境声衔接短句旁白。", "source": "保留现场声音。",
                      "music": music,
                      "silent": "静音，通过画面和剪辑节奏传递信息。"}[cfg.audio_mode],
        ending=draft.beats[-1].end + "。",
    )


def _storyboard_context(task, shots):
    story = task.inputs.get("story_gen", "")
    if len(story) > 12000:
        story = story[:6000] + "\n[长剧本中段省略]\n" + story[-6000:]
    return {
        "selected": task.indexes, "storyboard": shots, "brief": task.inputs.get("brief", {}),
        "story": story, "neighbors": task.inputs.get("_neighbors", []),
    }


def critique(task, shots) -> Verdict:
    return _consult("review", task, _storyboard_context(task, shots), Verdict)


def revise(task, shots) -> list[StoryboardScene]:
    return _consult("revise", task, _storyboard_context(task, shots), list[StoryboardScene])
