---
name: seedance-i2v-workflow
description: Optimize Doubao Seedance image-to-video and multimodal video generation workflows in this project. Use when tuning storyboard prompts, first-frame or first-last-frame image-to-video prompts, Ark content generation task payloads, video model parameters, reference image ordering, retry strategy, or quality failure fixes for Seedance/Volcengine media generation.
---

# Seedance I2V Workflow

## Overview

Use this skill to convert storyboard scenes and reference assets into stable Seedance video-generation requests for the project backend. Keep prompts cinematic but constrained: one main action, clear camera language, ordered material references, and no generated on-screen text.

## Workflow

1. Identify the generation mode:
   - `first_frame_only`: one image anchors the starting frame.
   - `first_last_frame`: two images anchor start and end states; use for continuity.
   - `reference_image`: 1-9 ordered images guide subject, product, style, logo, or scene.
   - `text_only`: no reference image is available.

2. Shape the prompt:
   - Start with subject and environment.
   - Add exactly one visual action.
   - Add shot type, composition, light, style, and camera movement.
   - For storyboard output, separate `ai_visual_prompt` for reference images from `seedance_prompt` for video generation.
   - Fill `first_frame_intent`, `last_frame_intent`, and `motion_between_frames` so first-last-frame generation has two stable visual states and one controlled motion.
   - Put captions, prices, slogans, QR codes, and phone numbers in post-production fields only.
   - If references are provided, refer to them as `图片1`, `图片2`, `视频1`, or `音频1` according to request order; never refer to asset IDs in the prompt.

3. Shape the request:
   - Use `content[0] = {"type": "text", "text": prompt}`.
   - Add image references as `{"type": "image_url", "image_url": {"url": ...}, "role": ...}`.
   - Use `role="first_frame"` and `role="last_frame"` for first/last-frame flows.
   - Use `role="reference_image"` for Seedance 2.0 multimodal reference generation.
   - Set `return_last_frame=true` when chaining multiple clips.
   - Prefer `ratio="adaptive"` when input image ratio may not exactly match the output video.

4. Poll and persist:
   - Create tasks through `/contents/generations/tasks` or the Ark SDK.
   - Poll `queued`, `running`, and similar non-terminal states until `succeeded` or failure.
   - Extract `content.video_url`, `content.last_frame_url`, `usage`, `id`, and `error`.
   - Download or transfer returned video URLs promptly; generated video URLs are temporary.

## Prompt Rules

- Use short, controllable motion words: stable, natural, slow push-in, slight handheld, smooth pan.
- Avoid asking one clip to perform multiple beats. Split cuts when a subject changes action, camera position, scene, outfit, or product state.
- Keep product/logo/text fidelity expectations realistic. For exact copy, use post-production overlays.
- For first-last-frame prompts, describe the transition between two compatible states instead of demanding a sudden transformation.
- For people or hands, add explicit quality constraints: natural hands, clear face, stable identity, no extra fingers.
- For vertical short videos, include safe-area constraints and keep important subject matter away from edges.

## Request Defaults

In this project, prefer these `.env` defaults for real Volcengine media generation:

```env
MEDIA_PROVIDER=volcengine
VOLCENGINE_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
VIDEO_MODEL=doubao-seedance-2-0-260128
VIDEO_GENERATION_MODE=first_last_frame
VIDEO_RATIO=adaptive
VIDEO_RESOLUTION=720p
VIDEO_DURATION=5
VIDEO_RETURN_LAST_FRAME=true
VIDEO_POLL_INTERVAL=10
VIDEO_MAX_WAIT_TIME=900
VIDEO_WATERMARK=false
```

Use `doubao-seedance-2-0-fast-260128` when throughput matters more than maximum quality. Use the standard Seedance 2.0 model when first/last-frame stability, editing, or subject consistency matters more.

## Troubleshooting

- **Frame jumps or stretching**: crop source images to the target ratio or use `VIDEO_RATIO=adaptive`.
- **Subject drift**: reduce action complexity, add stronger subject descriptors, and use first-last-frame mode.
- **Bad text in frame**: remove all exact text from `ai_visual_prompt`; put it in `caption`.
- **Weak motion**: replace vague mood words with a concrete visual action and camera movement.
- **Task queues slowly**: reduce `PARALLEL_VIDEO_WORKERS`, use `service_tier=flex` only when offline latency is acceptable, or choose a fast model variant.

## References

Read `references/ark-seedance.md` when changing API parameters, request content roles, model selection, or quality/retry behavior.
