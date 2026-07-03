"""
参考图生成节点
根据分镜生成首尾帧或参考图
"""
import os
import json
import requests
from typing import List, Dict
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk import ImageGenerationClient
from coze_coding_dev_sdk.s3 import S3SyncStorage
from graphs.state import GenerateRefImagesInput, GenerateRefImagesOutput


def generate_ref_images_node(state: GenerateRefImagesInput, config: RunnableConfig, runtime: Runtime[Context]) -> GenerateRefImagesOutput:
    """
    title: 参考图生成
    desc: 根据分镜生成首尾帧或参考图，用于视频生成
    integrations: 图片生成, 对象存储
    """
    ctx = runtime.context

    # 读取配置文件
    cfg_file = os.path.join(os.getenv("COZE_WORKSPACE_PATH"), "assets/video_settings.json")
    with open(cfg_file, 'r') as fd:
        video_config = json.load(fd)

    generation_mode = video_config.get("generation_mode", "first_last_frame")
    image_config = video_config.get("image_generation", {})
    size = image_config.get("size", "2K")
    watermark = image_config.get("watermark", False)
    reference_count = image_config.get("reference_count", 4)

    # 初始化客户端
    custom_headers = {
        "x-model-id": "doubao-seedream-5-0-260128"
    }
    image_client = ImageGenerationClient(ctx=ctx, custom_headers=custom_headers)

    storage = S3SyncStorage(
        endpoint_url=os.getenv("COZE_BUCKET_ENDPOINT_URL"),
        access_key="",
        secret_key="",
        bucket_name=os.getenv("COZE_BUCKET_NAME"),
        region="cn-beijing",
    )

    reference_images = []

    print("=" * 80)
    print("开始生成参考图（按分镜）")
    print(f"生成模式: {generation_mode}")
    print(f"分镜数量: {len(state.storyboard)}")
    print("=" * 80)
    print()

    for idx, scene in enumerate(state.storyboard):
        scene_index = scene.get("scene_index", idx + 1)
        scene_description = scene.get("description", f"Scene {scene_index}")

        print(f"[分镜{scene_index}] 开始处理...")
        print(f"  描述: {scene_description[:80]}...")

        scene_refs = {
            "scene_index": scene_index,
            "description": scene_description
        }

        try:
            if generation_mode == "first_last_frame":
                # 首尾帧模式：生成2张图片（首帧和尾帧）
                print(f"  生成模式: 首尾帧（生成2张图片）")

                # 生成首帧
                first_frame_prompt = f"{scene_description}的起始画面"
                first_response = image_client.generate(
                    prompt=first_frame_prompt,
                    size=size,
                    watermark=watermark
                )

                if first_response.success and first_response.image_urls:
                    first_frame_url = upload_and_save_image(
                        storage,
                        first_response.image_urls[0],
                        f"scene_{scene_index}_first_frame.png",
                        scene_index,
                        "first_frame"
                    )
                    scene_refs["first_frame_url"] = first_frame_url
                    print(f"  ✅ 首帧生成成功")

                # 生成尾帧
                last_frame_prompt = f"{scene_description}的结束画面"
                last_response = image_client.generate(
                    prompt=last_frame_prompt,
                    size=size,
                    watermark=watermark
                )

                if last_response.success and last_response.image_urls:
                    last_frame_url = upload_and_save_image(
                        storage,
                        last_response.image_urls[0],
                        f"scene_{scene_index}_last_frame.png",
                        scene_index,
                        "last_frame"
                    )
                    scene_refs["last_frame_url"] = last_frame_url
                    print(f"  ✅ 尾帧生成成功")

            elif generation_mode == "first_frame_only":
                # 仅首帧模式：生成1张图片（首帧）
                print(f"  生成模式: 仅首帧（生成1张图片）")

                first_frame_prompt = f"{scene_description}的画面"
                response = image_client.generate(
                    prompt=first_frame_prompt,
                    size=size,
                    watermark=watermark
                )

                if response.success and response.image_urls:
                    first_frame_url = upload_and_save_image(
                        storage,
                        response.image_urls[0],
                        f"scene_{scene_index}_first_frame.png",
                        scene_index,
                        "first_frame"
                    )
                    scene_refs["first_frame_url"] = first_frame_url
                    print(f"  ✅ 首帧生成成功")

            elif generation_mode == "reference_image":
                # 参考图模式：生成多张参考图
                print(f"  生成模式: 参考图（生成{reference_count}张图片）")

                reference_urls = []
                for ref_idx in range(reference_count):
                    ref_prompt = f"{scene_description}的参考画面{ref_idx + 1}"
                    response = image_client.generate(
                        prompt=ref_prompt,
                        size=size,
                        watermark=watermark
                    )

                    if response.success and response.image_urls:
                        ref_url = upload_and_save_image(
                            storage,
                            response.image_urls[0],
                            f"scene_{scene_index}_reference_{ref_idx + 1}.png",
                            scene_index,
                            f"reference_{ref_idx + 1}"
                        )
                        reference_urls.append(ref_url)

                scene_refs["reference_urls"] = reference_urls
                print(f"  ✅ 生成{len(reference_urls)}张参考图")

            elif generation_mode == "text_only":
                # 文生图模式：不生成图片
                print(f"  生成模式: 文生图（不生成参考图）")

            else:
                print(f"  ❌ 未知生成模式: {generation_mode}")

            reference_images.append(scene_refs)

        except Exception as e:
            print(f"  ❌ 生成失败: {e}")
            # 即使失败也要添加空记录，保持列表顺序
            scene_refs["error"] = str(e)
            reference_images.append(scene_refs)

        print()

    print("=" * 80)
    print(f"参考图生成完成！共处理 {len(reference_images)} 个分镜")
    print("=" * 80)

    return GenerateRefImagesOutput(reference_images=reference_images)


def upload_and_save_image(
    storage: S3SyncStorage,
    image_url: str,
    file_name: str,
    scene_index: int,
    image_type: str
) -> str:
    """
    下载图片并上传到对象存储

    Args:
        storage: S3存储客户端
        image_url: 图片URL
        file_name: 文件名
        scene_index: 分镜序号
        image_type: 图片类型（first_frame/last_frame/reference_1等）

    Returns:
        对象存储的访问URL
    """
    # 下载图片
    img_data = requests.get(image_url).content

    # 上传到对象存储
    storage_key = storage.upload_file(
        file_content=img_data,
        file_name=f"scenes/scene_{scene_index}/{file_name}",
        content_type="image/png"
    )

    # 生成访问URL
    access_url = storage.generate_presigned_url(
        key=storage_key,
        expire_time=86400 * 7  # 7天有效期
    )

    return access_url
