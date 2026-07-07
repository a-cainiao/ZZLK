---
name: seedream-image-workflow
description: Optimize Doubao Seedream image generation in this project. Use when tuning reference-image prompts, multi-reference image inputs, sequential image generation for first/last-frame pairs, image API payloads, local persistence of temporary Seedream URLs, or visual consistency issues in backend reference image generation.
---

# Seedream Image Workflow

## Overview

Use this skill to produce stable reference images for the project backend. Keep the image request explicit: say which input image is being referenced, what must stay fixed, what may change, and how many related images should be generated.

## Workflow

1. Choose the image mode:
   - Text-to-image: no usable reference image is available.
   - Reference image generation: pass role, scene, object, or style references through the `image` field.
   - Sequential pair: generate 2 related images for the same shot's first and last frames.
   - Fallback pair: generate first frame, then use it as a reference image for the last frame.

2. Shape the prompt:
   - Describe subject, stable identity traits, scene layout, key objects, composition, light, and style.
   - If images are provided, refer to them as `参考图1`, `参考图2`, and so on, matching request order.
   - State the invariant visual anchors: same person, clothing, hairstyle, prop count, scene layout, camera distance, and light direction.
   - State the allowed change: only the start/end state implied by the motion.
   - Put exact text, price, slogan, QR code, phone number, and subtitles outside the generated image.

3. Shape the request:
   - Use `/images/generations` through the existing HTTP adapter, not a platform-bound runtime.
   - Use `image` for up to 14 reference inputs.
   - For first/last-frame generation, reserve 2 outputs and pass at most 13 reference inputs.
   - Use `sequential_image_generation="auto"` and `sequential_image_generation_options.max_images=2` for paired outputs.
   - Use `response_format="url"` or `b64_json`; when URL is used, download immediately because generated URLs are temporary.

4. Persist and review:
   - Save images and metadata under `runtime/media/reference_images/{run_id}/`.
   - Metadata should include prompt, request payload, model, remote URL, local path, actual size, raw response, and sequence index.
   - Review contact sheets before video generation when scenes contain recurring people, fixed locations, or products.

## Prompt Formula

Use:

```text
参考图说明；固定视觉锚点；首帧状态；尾帧状态；只允许变化；构图安全区；禁止项。
```

Avoid:

- Vague frame states like `起始画面` or `结束画面`.
- Big scene changes between first and last frame.
- Prompt dumps of Python dictionaries or raw manifests.
- Asking the image model to render accurate Chinese text.

## Troubleshooting

- **Subject drift**: add stronger visual anchors and use sequential pair generation.
- **Tail frame looks redrawn**: use first frame as a reference for the tail-frame fallback.
- **Old images pollute review**: isolate output by `run_id`.
- **URL expires**: download provider URLs immediately and store local paths in metadata.
- **Bad hands or text**: keep exact text out of image prompts and add explicit negative constraints.

## References

Read `references/ark-seedream.md` when changing API payload fields, pair-generation logic, prompt templates, or persistence behavior.
