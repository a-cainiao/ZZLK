# Ark Seedream Notes

## API Shape

Generate images with:

```json
{
  "model": "doubao-seedream-5-0-260128",
  "prompt": "<prompt>",
  "size": "2K",
  "response_format": "url",
  "output_format": "jpeg",
  "watermark": false,
  "image": ["https://example.com/reference.png"],
  "sequential_image_generation": "auto",
  "sequential_image_generation_options": {"max_images": 2},
  "optimize_prompt_options": {"mode": "standard"}
}
```

Use the project's existing `backend/src/services/media.py` adapter. Do not add vendor-bound runtime dependencies unless the project direction changes.

## Reference Inputs

- Input image formats: URL or `data:image/<format>;base64,<payload>`.
- Maximum reference inputs: 14.
- For first/last-frame pairs, pass at most 13 reference inputs so 2 outputs keep the total at 15.
- Prompt references must match request order: `参考图1`, `参考图2`, `参考图3`.
- Local `file://` paths are useful for review but should not be sent to the real API.

## Sequential Pairs

Use one sequential request for a same-shot first/last-frame pair:

```text
生成一组共 2 张连续的竖屏参考图。
第 1 张图是首帧：...
第 2 张图是尾帧：...
必须保持同一人物、服装、场景、关键物体、镜头距离和光线。
只允许动作状态变化。
```

If the API returns only one image, keep it as the first frame and generate the last frame with the first-frame URL prepended to the reference image list.

## Persistence

Seedream URL responses are temporary. Always save each returned URL into `runtime/media/reference_images/{run_id}/` and write a paired metadata file containing:

- `prompt`
- `request_payload`
- `image_url`
- `local_image_path`
- `image_model`
- `image_size`
- `actual_size`
- `sequence_index`
- raw provider response

## Project Defaults

```env
IMAGE_MODEL=doubao-seedream-5-0-260128
IMAGE_SIZE=2K
IMAGE_RESPONSE_FORMAT=url
IMAGE_OUTPUT_FORMAT=jpeg
IMAGE_OPTIMIZE_PROMPT_MODE=standard
IMAGE_REFERENCE_FRAME_MODE=first_last_frame
IMAGE_REFERENCE_PAIR_MODE=sequential_pair
IMAGE_SAVE_REMOTE=true
IMAGE_WATERMARK=false
```

## Prompt Checklist

- Stable subject identity and physical descriptors.
- Stable clothing, hairstyle, prop count, scene layout, camera distance, and light direction.
- One allowed state change between first and last frame.
- Vertical composition and safe area when the target video is 9:16.
- No generated subtitles, prices, QR codes, phone numbers, watermarks, or exact Chinese signage.
