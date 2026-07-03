"""
素材库管理节点
管理所有素材的存储和访问
"""
import os
import json
from typing import Dict, List
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime
from coze_coding_utils.runtime_ctx.context import Context
from coze_coding_dev_sdk.s3 import S3SyncStorage
from graphs.state import AssetManagementInput, AssetManagementOutput


def asset_management_node(state: AssetManagementInput, config: RunnableConfig, runtime: Runtime[Context]) -> AssetManagementOutput:
    """
    title: 素材库管理
    desc: 将剧本、分镜、参考图、视频等素材保存到对象存储
    integrations: 对象存储
    """
    ctx = runtime.context

    # 初始化存储客户端
    storage = S3SyncStorage(
        endpoint_url=os.getenv("COZE_BUCKET_ENDPOINT_URL"),
        access_key="",
        secret_key="",
        bucket_name=os.getenv("COZE_BUCKET_NAME"),
        region="cn-beijing",
    )

    asset_library = {
        "script": {},
        "storyboard": {},
        "reference_images": {},
        "video_segments": {},
        "final_video": {},
        "quality_report": {}
    }

    # 保存剧本
    if state.script:
        script_key = storage.upload_file(
            file_content=state.script.encode("utf-8"),
            file_name="assets/script.txt",
            content_type="text/plain"
        )
        script_url = storage.generate_presigned_url(key=script_key, expire_time=86400 * 7)
        asset_library["script"] = {"key": script_key, "url": script_url}

    # 保存分镜
    if state.storyboard:
        storyboard_json = json.dumps(state.storyboard, ensure_ascii=False, indent=2)
        storyboard_key = storage.upload_file(
            file_content=storyboard_json.encode("utf-8"),
            file_name="assets/storyboard.json",
            content_type="application/json"
        )
        storyboard_url = storage.generate_presigned_url(key=storyboard_key, expire_time=86400 * 7)
        asset_library["storyboard"] = {"key": storyboard_key, "url": storyboard_url}

    # 保存参考图
    if state.reference_images:
        for scene_ref in state.reference_images:
            if isinstance(scene_ref, dict):
                scene_index = scene_ref.get("scene_index", "unknown")
                asset_library["reference_images"][f"scene_{scene_index}"] = {
                    "description": scene_ref.get("description"),
                    "first_frame_url": scene_ref.get("first_frame_url"),
                    "last_frame_url": scene_ref.get("last_frame_url"),
                    "reference_urls": scene_ref.get("reference_urls", [])
                }

    # 保存视频片段
    if state.video_segments:
        for segment in state.video_segments:
            scene_index = segment.get("scene_index", 0)
            video_url = segment.get("video_url", "")

            if video_url:
                try:
                    video_key = storage.upload_from_url(url=video_url)
                    access_url = storage.generate_presigned_url(key=video_key, expire_time=86400 * 7)

                    asset_library["video_segments"][f"scene_{scene_index}"] = {
                        "key": video_key,
                        "url": access_url
                    }
                except Exception as e:
                    print(f"保存视频片段 {scene_index} 失败: {e}")

    # 保存最终视频
    if state.final_video_url:
        try:
            final_video_key = storage.upload_from_url(url=state.final_video_url)
            final_video_url = storage.generate_presigned_url(key=final_video_key, expire_time=86400 * 7)

            asset_library["final_video"] = {
                "key": final_video_key,
                "url": final_video_url
            }
        except Exception as e:
            print(f"保存最终视频失败: {e}")

    # 保存质量报告
    if state.quality_report:
        quality_report_json = json.dumps(state.quality_report, ensure_ascii=False, indent=2)
        quality_report_key = storage.upload_file(
            file_content=quality_report_json.encode("utf-8"),
            file_name="assets/quality_report.json",
            content_type="application/json"
        )
        quality_report_url = storage.generate_presigned_url(key=quality_report_key, expire_time=86400 * 7)
        asset_library["quality_report"] = {"key": quality_report_key, "url": quality_report_url}

    return AssetManagementOutput(asset_library=asset_library)
