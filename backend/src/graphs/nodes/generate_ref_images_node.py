"""Reference image generation node."""
from __future__ import annotations

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState, ReferenceImageSet
from services.assets import build_keywords, get_asset_library_service
from services.llm import render_prompt
from services.media import get_media_service
from settings import get_settings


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


def _asset_reference_instructions(asset_matches: list[object]) -> str:
    lines: list[str] = []
    for index, item in enumerate(asset_matches[:13], start=1):
        name = str(getattr(item, "name", "") or "素材")
        asset_type = str(getattr(item, "type", "") or "reference")
        if asset_type in {"role", "supporting_role"}:
            intent = "保持人物形象、年龄感、发型、服饰和气质"
        elif asset_type == "scene":
            intent = "保持场景布局、空间关系、光线和环境质感"
        elif asset_type == "object":
            intent = "保持物体款式、材质、颜色和数量"
        elif asset_type == "style":
            intent = "保持整体画风、配色、光影和质感"
        else:
            intent = "提取与本镜头相关的视觉特征"
        lines.append(f"参考图{index}：{name}（{asset_type}），用于{intent}。")
    return "\n".join(lines) if lines else "无参考图输入。"


def _matched_element_summary(matched: list[str], key_elements: list[object]) -> str:
    by_name = {str(getattr(item, "name", "")): item for item in key_elements}
    lines: list[str] = []
    for name in matched:
        item = by_name.get(name)
        description = str(getattr(item, "description", "") or "")
        lines.append(f"{name}：{description}" if description else name)
    return "\n".join(lines) if lines else "无固定角色/场景/物体命中。"


def _production_plan_summary(state: GlobalState) -> str:
    plan = state.production_plan
    parts = [
        f"标题：{plan.title}" if plan.title else "",
        f"风格：{plan.style}" if plan.style else "",
        f"品类：{plan.content_type}" if plan.content_type else "",
        f"平台：{plan.target_platform}",
        f"画幅：{plan.video_ratio}",
        f"分辨率：{plan.resolution}",
        f"要求：{'；'.join(plan.requirements)}" if plan.requirements else "",
    ]
    return "\n".join(part for part in parts if part)


def generate_ref_images_node(state: GlobalState) -> dict:
    media = get_media_service(model_config_for_stage(state, "generate_ref_images"))
    image_settings = get_settings().image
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
            "matched_element_summary": _matched_element_summary(matched, state.key_elements),
            "production_plan_summary": _production_plan_summary(state),
            "common_video_requirements": "；".join(state.common_video_requirements) or "无",
            "matched_assets_summary": _asset_reference_instructions(asset_matches),
            "negative_prompts": "；".join(state.production_plan.negative_prompts) or "无水印；避免错误文字；人物手指正常",
            "human_feedback": scene_feedback,
        }
        asset_reference_urls = [item.url or item.path for item in asset_matches if item.url or item.path]
        first_artifact = None
        first_frame_url = None
        last_frame_url = None
        last_artifact = None
        if image_settings.reference_frame_mode == "first_last_frame":
            first_artifact, last_artifact = media.generate_reference_image_pair(
                scene_index=scene.scene_index,
                pair_prompt=render_prompt(prompt.section("frame_pair"), prompt_values),
                first_frame_prompt=render_prompt(prompt.section("first_frame"), prompt_values),
                last_frame_prompt=render_prompt(prompt.section("last_frame"), prompt_values),
                reference_urls=asset_reference_urls,
            )
            first_frame_url = first_artifact.url
            last_frame_url = last_artifact.url if last_artifact else None
        else:
            first_artifact = media.generate_reference_image_artifact(
                scene_index=scene.scene_index,
                prompt=render_prompt(prompt.section("first_frame"), prompt_values),
                image_type="first_frame",
                reference_urls=asset_reference_urls,
            )
            first_frame_url = first_artifact.url
        generated_reference_urls = [url for url in [first_frame_url, last_frame_url] if url]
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
                first_frame_local_path=first_artifact.local_path,
                last_frame_local_path=last_artifact.local_path if last_artifact else "",
                reference_urls=[*asset_reference_urls, *generated_reference_urls],
                matched_elements=matched,
                matched_assets=asset_matches,
                keywords=generated_keywords,
                generation_metadata={
                    "reference_frame_mode": image_settings.reference_frame_mode,
                    "reference_pair_mode": image_settings.reference_pair_mode,
                    "first_frame": first_artifact.__dict__,
                    "last_frame": last_artifact.__dict__ if last_artifact else None,
                    "asset_reference_count": len(asset_reference_urls),
                },
            )
        )

    return {"reference_images": references}
