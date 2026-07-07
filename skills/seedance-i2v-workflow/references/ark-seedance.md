# Ark Seedance Notes

## API Shape

Create a video task with:

```json
{
  "model": "doubao-seedance-2-0-260128",
  "content": [
    {"type": "text", "text": "<prompt>"},
    {"type": "image_url", "image_url": {"url": "<url>"}, "role": "reference_image"}
  ],
  "ratio": "adaptive",
  "duration": 5,
  "watermark": false,
  "return_last_frame": true
}
```

Poll task status until success or failure. Expected status values include `queued`, `running`, `succeeded`, `failed`, and `expired`. On success, read `content.video_url`; if `return_last_frame` is enabled, also read `content.last_frame_url`.

## Content Roles

- `first_frame`: starting image for first-frame generation.
- `last_frame`: ending image for first-last-frame generation.
- `reference_image`: multimodal Seedance 2.0 reference image. Pass images in the same order that the prompt uses as `图片1`, `图片2`, and so on.
- `reference_video`: video reference for action, camera, or effects.
- `reference_audio`: audio reference for voice, music, or rhythm.

## Constraints To Preserve In Code

- Image inputs can be URL, base64, or Ark asset IDs. Avoid local `file://` paths for real API calls.
- Seedance 2.0 multimodal reference generation supports 1-9 images.
- Reference videos are limited to short clips; keep total video reference duration within 15 seconds.
- Generated video URLs are temporary, so downstream storage should download or transfer results instead of treating URLs as permanent.
- For first-frame or first-last-frame generation, matching input image ratio to requested output ratio reduces frame jumps. `ratio=adaptive` is a practical default when ratios are unknown.

## Prompt Formula

Use:

```text
主体与身份特征，场景环境，单一动作，景别与构图，光线色彩，风格质感，运镜。纯净画面，无字幕、无水印、无二维码、无乱码文字。
```

Storyboard fields should be split by purpose:

- `content_type`: selected video category, such as `product_demo`, `local_life`, `brand_promo`, `story_drama`, or `knowledge`.
- `shot_function`: the beat function in the category strategy, such as `hook`, `detail`, `proof`, `reaction`, or `cta`.
- `ai_visual_prompt`: static visual prompt for reference image generation.
- `first_frame_intent`: stable starting image state.
- `last_frame_intent`: stable ending image state.
- `motion_between_frames`: one continuous motion between those states.
- `seedance_prompt`: final image-to-video prompt, ready for Ark content generation.

For product or commerce videos, keep exact price, slogan, CTA, QR code, and phone number outside the generated frame. Store those in the storyboard `caption` field for later compositing.
