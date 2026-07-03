"""
视频生产工作流状态定义
包含全局状态、图输入输出、以及各节点的独立出入参定义
"""
from typing import List, Dict, Optional, Literal
from pydantic import BaseModel, Field

# ==================== 全局状态 ====================
class GlobalState(BaseModel):
    """工作流全局状态"""
    user_request: str = Field(..., description="用户输入的视频创作需求")
    script: str = Field(default="", description="生成的完整剧本")
    storyboard: List[Dict] = Field(default=[], description="分镜列表")
    key_elements: List[Dict] = Field(default=[], description="关键元素（角色、场景）")
    reference_images: List[Dict] = Field(default=[], description="参考图列表（按分镜分类，每个分镜包含首尾帧/参考图）")
    asset_library: Dict = Field(default={}, description="素材库（包含所有素材的key和URL）")
    video_segments: List[Dict] = Field(default=[], description="生成的视频片段列表")
    quality_report: Dict = Field(default={}, description="质量评估报告")
    final_video_url: str = Field(default="", description="最终合成的视频URL")
    retry_count: int = Field(default=0, description="重试次数")
    max_retry: int = Field(default=3, description="最大重试次数")
    is_quality_passed: bool = Field(default=False, description="质量是否通过")

# ==================== 工作流输入输出 ====================
class GraphInput(BaseModel):
    """工作流输入"""
    user_request: str = Field(..., description="用户输入的视频创作需求，如'制作一个关于城市夜景的宣传视频'")

class GraphOutput(BaseModel):
    """工作流输出"""
    final_video_url: str = Field(..., description="最终合成的视频URL")
    quality_report: Dict = Field(default={}, description="质量评估报告")

# ==================== 剧本生成节点 ====================
class ScriptGenInput(BaseModel):
    """剧本生成节点输入"""
    user_request: str = Field(..., description="用户输入的视频创作需求")

class ScriptGenOutput(BaseModel):
    """剧本生成节点输出"""
    script: str = Field(..., description="生成的完整剧本文本")

# ==================== 关键元素提取节点 ====================
class ExtractElementsInput(BaseModel):
    """关键元素提取节点输入"""
    script: str = Field(..., description="剧本文本")

class ExtractElementsOutput(BaseModel):
    """关键元素提取节点输出"""
    key_elements: List[Dict] = Field(..., description="关键元素列表（角色、场景）")

# ==================== 参考图生成节点 ====================
class GenerateRefImagesInput(BaseModel):
    """参考图生成节点输入"""
    storyboard: List[Dict] = Field(..., description="分镜列表")

class GenerateRefImagesOutput(BaseModel):
    """参考图生成节点输出"""
    reference_images: List[Dict] = Field(..., description="参考图列表（按分镜分类），每个元素包含scene_index, first_frame_url, last_frame_url, reference_urls等")

# ==================== 素材库管理节点 ====================
class AssetManagementInput(BaseModel):
    """素材库管理节点输入"""
    script: str = Field(default="", description="剧本")
    storyboard: List[Dict] = Field(default=[], description="分镜列表")
    reference_images: List[Dict] = Field(default=[], description="参考图列表")
    video_segments: List[Dict] = Field(default=[], description="视频片段")
    final_video_url: str = Field(default="", description="最终视频URL")
    quality_report: Dict = Field(default={}, description="质量报告")

class AssetManagementOutput(BaseModel):
    """素材库管理节点输出"""
    asset_library: Dict = Field(..., description="素材库（key和URL映射）")

# ==================== 分镜规划节点 ====================
class StoryboardInput(BaseModel):
    """分镜规划节点输入"""
    script: str = Field(..., description="剧本文本")

class StoryboardOutput(BaseModel):
    """分镜规划节点输出"""
    storyboard: List[Dict] = Field(..., description="分镜列表，每个元素包含镜头号、景别、画面描述、时长等信息")

# ==================== 视频素材生成节点 ====================
class VideoSegmentInput(BaseModel):
    """视频片段生成节点输入（子图循环项）"""
    scene_index: int = Field(..., description="场景索引")
    scene_description: str = Field(..., description="场景描述")
    duration: int = Field(default=5, description="视频时长（秒）")

class VideoSegmentOutput(BaseModel):
    """视频片段生成节点输出（子图循环项）"""
    video_url: str = Field(..., description="生成的视频URL")
    scene_index: int = Field(..., description="场景索引")

class VideoBatchGenInput(BaseModel):
    """批量视频生成节点输入"""
    storyboard: List[Dict] = Field(..., description="分镜列表")

class VideoBatchGenOutput(BaseModel):
    """批量视频生成节点输出"""
    video_segments: List[Dict] = Field(..., description="生成的视频片段列表")

# ==================== 质量评估节点 ====================
class QualityCheckInput(BaseModel):
    """质量评估节点输入"""
    video_segments: List[Dict] = Field(..., description="待评估的视频片段列表")
    storyboard: List[Dict] = Field(..., description="原始分镜列表")

class QualityCheckOutput(BaseModel):
    """质量评估节点输出"""
    quality_report: Dict = Field(..., description="质量评估报告")
    is_quality_passed: bool = Field(..., description="质量是否通过")

# ==================== 循环控制判断 ====================
class ShouldRetryInput(BaseModel):
    """是否需要重试的判断输入"""
    is_quality_passed: bool = Field(..., description="质量是否通过")
    retry_count: int = Field(..., description="当前重试次数")
    max_retry: int = Field(..., description="最大重试次数")

# ==================== 视频整合节点 ====================
class VideoIntegrationInput(BaseModel):
    """视频整合节点输入"""
    video_segments: List[Dict] = Field(..., description="通过质量检查的视频片段列表")
    storyboard: List[Dict] = Field(default=[], description="分镜列表（用于字幕生成）")

class VideoIntegrationOutput(BaseModel):
    """视频整合节点输出"""
    final_video_url: str = Field(..., description="最终合成的视频URL")

# ==================== 重试循环调用节点 ====================
class RetryLoopCallInput(BaseModel):
    """重试循环调用节点输入"""
    storyboard: List[Dict] = Field(..., description="分镜列表")
    reference_images: List[Dict] = Field(default=[], description="参考图列表（按分镜分类）")

class RetryLoopCallOutput(BaseModel):
    """重试循环调用节点输出"""
    video_segments: List[Dict] = Field(..., description="生成的视频片段列表")
    quality_report: Dict = Field(default={}, description="质量评估报告")
    is_quality_passed: bool = Field(..., description="质量是否通过")
