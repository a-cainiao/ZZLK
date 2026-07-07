"""Reference image generation node."""
from __future__ import annotations

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState, ReferenceImageSet
from services.assets import build_keywords, get_asset_library_service
from services.llm import render_prompt
from services.media import get_media_service


def _match_elements(scene_desc: str, element_names: list[str]) -> list[str]:
    scene_keywords = set(build_keywords(scene_desc))
    matched: list[str] = []
    for name in element_names:
        name_keywords = set(build_keywords(name))
        if name and (name.lower() in scene_desc.lower() or scene_keywords & name_keywords):
            matched.append(name)
    return matched


def _scene_text_for_matching(scene: object) -> str:
    return " ".join(
        str(getattr(scene, field, "") or "")
        for field in [
            "title",
            "scene",
            "description",
            "visual_action",
            "ai_visual_prompt",
            "first_frame_intent",
            "last_frame_intent",
            "motion_between_frames",
            "seedance_prompt",
            "caption",
        ]
    )


def generate_ref_images_node(state: GlobalState) -> dict:
    media = get_media_service(model_config_for_stage(state, "generate_ref_images"))
    asset_service = get_asset_library_service()
    prompt = load_prompt("reference_image")
    element_names = [item.name for item in state.key_elements]
    previous_by_scene = {item.scene_index: item for item in state.reference_images}
    target_scene_indexes = set(state.target_scene_indexes)
    references: list[ReferenceImageSet] = []

    for scene in state.storyboard:
        if target_scene_indexes and scene.scene_index not in target_scene_indexes:
            previous = previous_by_scene.get(scene.scene_index)
            if previous:
                references.append(previous)
                continue

        scene_text = _scene_text_for_matching(scene)
        scene_prompt = scene.ai_visual_prompt or scene.description
        matched = _match_elements(scene_text, element_names)
        asset_matches = asset_service.match_assets(
            scene_text=" ".join(
                [
                    scene_text,
                    state.production_plan.style,
                    " ".join(scene.requirements),
                    feedback_context(state.human_feedback, stage="generate_ref_images", scene_index=scene.scene_index),
                ]
            ),
            assets=state.available_assets,
        )
        asset_names = [item.name for item in asset_matches]
        matched_hint = "；".join([*matched, *asset_names])
        style_hint = matched_hint or state.production_plan.style or "整体风格一致"
        scene_feedback = feedback_context(
            state.human_feedback,
            stage="generate_ref_images",
            scene_index=scene.scene_index,
        )
        prompt_values = {
            "scene_index": scene.scene_index,
            "scene_description": scene_prompt,
            "first_frame_intent": scene.first_frame_intent or scene_prompt,
            "last_frame_intent": scene.last_frame_intent or scene_prompt,
            "motion_between_frames": scene.motion_between_frames or scene.visual_action,
            "style_hint": style_hint,
            "matched_elements": "、".join(matched) if matched else "无",
            "production_plan": state.production_plan.model_dump(),
            "common_video_requirements": state.common_video_requirements,
            "matched_assets": [item.model_dump() for item in asset_matches],
            "human_feedback": scene_feedback,
        }
        first_frame_url = media.generate_reference_image(
            scene_index=scene.scene_index,
            prompt=render_prompt(prompt.section("first_frame"), prompt_values),
            image_type="first_frame",
        )
        last_frame_url = media.generate_reference_image(
            scene_index=scene.scene_index,
            prompt=render_prompt(prompt.section("last_frame"), prompt_values),
            image_type="last_frame",
        )
        asset_reference_urls = [item.url or item.path for item in asset_matches if item.url or item.path]
        generated_keywords = build_keywords(
            scene_text,
            style_hint,
            " ".join(state.common_video_requirements),
            scene_feedback,
        )
        references.append(
            ReferenceImageSet(
                scene_index=scene.scene_index,
                description=scene_prompt,
                first_frame_url=first_frame_url,
                last_frame_url=last_frame_url,
                reference_urls=[*asset_reference_urls, first_frame_url, last_frame_url],
                matched_elements=matched,
                matched_assets=asset_matches,
                keywords=generated_keywords,
            )
        )

    return {"reference_images": references}
