"""Translate a measured local speech overrun into a reviewable, single-shot draft."""
from __future__ import annotations

import re

from services.offline_speech import SpeechTooLong
from services.project_media import SPEECH_RATE, voice_capacities
from services.studio_runtime import fingerprint


def _identity(state, index):
    shots = state["outputs"].get("storyboard", [])
    shot = next((r for r in shots if r["scene_index"] == index), None)
    if not shot or index not in state["valid"].get("storyboard", []):
        return None
    version = next((r.get("version_id") for r in state["outputs"].get("voiceover", [])
                    if r["scene_index"] == index), None)
    edit = state.get("edit_decision") or {}
    return fingerprint([shot["dialogue_or_voiceover"], shot["duration"], version, edit.get("id")])


def measure(state, error: SpeechTooLong):
    index = error.index
    capacities = voice_capacities((state.get("edit_decision") or {}).get("cuts", []))
    frames = min(error.capacity, capacities.get(index, error.capacity))
    return dict(scene_index=index, required_seconds=round(error.seconds, 3),
                available_seconds=round(frames / SPEECH_RATE, 4), identity=_identity(state, index))


def current(state, timing):
    return timing.get("identity") and timing["identity"] == _identity(state, timing["scene_index"])


def advice(state, index, timing):
    shot = next(r for r in state["outputs"]["storyboard"] if r["scene_index"] == index)
    text = shot["dialogue_or_voiceover"]
    info = dict(scene_index=index, text=text, available_seconds=shot["duration"])
    if not timing or not current(state, timing):
        return info
    # A proportional length estimate is only a hint. Never truncate a word or
    # drop a clause in the saved script without the writer's explicit choice.
    budget = max(1, int(len(text) * timing["available_seconds"] / timing["required_seconds"] * .9))
    info.update(available_seconds=timing["available_seconds"], required_seconds=timing["required_seconds"],
                suggested_length=budget)
    ends = [m.end() for m in re.finditer(r"[。！？!?]+[”」』’]?|[.](?=\s|$)", text) if m.end() <= budget]
    if ends and (draft := text[:ends[-1]].strip()) and draft != text.strip():
        info["suggestion"] = draft
    return info
