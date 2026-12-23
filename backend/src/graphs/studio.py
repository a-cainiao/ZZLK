"""Single source of truth for the studio canvas, planner and execution scopes."""
from typing import Literal

from services.studio_assets import CardID
from services.seedance import VideoChoice

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from services.shot_design import MAX_SHOTS, FrameMode, Strategy


class Step(BaseModel):
    id: str
    label: str
    deps: list[str]
    agent: str
    description: str
    scope: Literal["project", "scene"]
    kind: str


def _step(key, label, deps, agent, description, kind, per_shot=False):
    return Step(id=key, label=label, deps=deps, agent=agent, description=description,
                scope="scene" if per_shot else "project", kind=kind)


STEPS = [
    _step("brief", "主题策划", [], "导演", "确定创意方向、时长、镜头数和画幅。", "text"),
    _step("outline_gen", "故事大纲", ["brief"], "编剧", "围绕主题设计开场、铺垫和结尾。", "text"),
    _step("story_gen", "完整剧本", ["outline_gen"], "编剧", "扩写剧本，按项目声音模式安排对白和旁白。", "text"),
    _step("key_elements", "要素提取", ["story_gen"], "美术", "提取角色、场景和道具，建立可复用的身份。", "asset"),
    _step("storyboard", "分镜设计", ["key_elements"], "分镜师", "读取要素清单，为每镜安排主体、动作、时长和参考帧。", "text", True),
    _step("asset_binding", "素材绑定", ["storyboard"], "美术", "按每镜入画要素匹配已锁定的角色、造型和场景。没有基准图时沿用剧本设定。", "asset", True),
    _step("generate_ref_images", "参考帧", ["asset_binding"], "摄影", "按镜头选用首帧或首尾帧，预览可调整数量，默认模拟。", "image", True),
    _step("video_generation", "视频片段", ["generate_ref_images"], "摄影", "按参考帧、动作和镜头时长制作片段，默认模拟。", "video", True),
    _step("quality_check", "片段质检", ["video_generation"], "审片", "核对镜号、片段和时长。模拟结果不代表画面质量。", "review", True),
    _step("voiceover", "声音安排", ["storyboard"], "声音", "按项目设置安排旁白、配乐、原声或静音。", "audio", True),
    _step("subtitles", "字幕对齐", ["voiceover"], "声音", "按镜头计算字幕起止时间。", "audio", True),
    _step("timeline", "剪辑时间线", ["quality_check", "subtitles"], "剪辑", "汇合通过检查的全部片段和声音轨道。", "edit"),
    _step("video_integration", "成片合成", ["timeline"], "剪辑", "生成剪辑清单。已有片段可在镜头素材中导出 MP4。", "video"),
    _step("asset_management", "交付归档", ["video_integration"], "导演", "归档镜头、声音和制作参数，保留产物版本。", "asset"),
]
BY_ID = {step.id: step for step in STEPS}
DEPS = {step.id: step.deps for step in STEPS}


def ancestors(node: str, *, blocked: set[str] | None = None) -> set[str]:
    """A forbidden step can only be supplied by a saved input. Stop its entire branch."""
    if blocked and node in blocked:
        return set()
    return {node}.union(*(ancestors(parent, blocked=blocked) for parent in DEPS[node]))


DOWNSTREAM = {key: [other for other in DEPS if other != key and key in ancestors(other)] for key in DEPS}


AudioMode = Literal["narration", "music", "source", "silent"]
DesignKey = Literal["duration_seconds", "scene_count", "ratio", "style", "audience", "audio_mode"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_request: str = Field(default="城市夜景宣传片", min_length=1, max_length=4000)
    duration_seconds: int = Field(default=15, ge=1, le=1800)
    scene_count: int = Field(default=3, ge=1, le=MAX_SHOTS)
    voiceover: bool = True
    audio_mode: AudioMode = "narration"
    music_key: str = Field(default="", pattern=r"^(?:[a-f0-9]{64}\.(?:mp3|wav|m4a))?$")
    music_name: str = Field(default="", max_length=140)
    design_sources: dict[DesignKey, Literal["local", "ai", "manual", "text"]] = Field(default_factory=dict)
    frame_mode: Strategy = "auto"
    frame_overrides: dict[int, FrameMode] = Field(default_factory=dict, max_length=MAX_SHOTS)
    video_config: VideoChoice | None = None
    video_overrides: dict[int, VideoChoice] = Field(default_factory=dict, max_length=MAX_SHOTS)
    ratio: Literal["9:16", "16:9", "1:1"] = "9:16"
    style: str = Field(default="", max_length=400)
    audience: str = Field(default="", max_length=200)
    requirements: str = Field(default="", max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def migrate_audio(cls, data):
        if isinstance(data, dict):
            if "audio_mode" not in data:
                return {**data, "audio_mode": "narration" if data.get("voiceover", True) else "source"}
            if "voiceover" not in data:
                return {**data, "voiceover": data["audio_mode"] == "narration"}
        return data

    @model_validator(mode="after")
    def validate_timing(self):
        if self.voiceover != (self.audio_mode == "narration"):
            raise ValueError("声音模式和旁白开关不一致，请重新选择声音模式")
        if any(i < 1 or i > self.scene_count for i in self.frame_overrides):
            raise ValueError("参考帧设置中有超出项目范围的镜头")
        if any(i < 1 or i > self.scene_count for i in self.video_overrides):
            raise ValueError("视频设置中有超出项目范围的镜头")
        if not self.scene_count <= self.duration_seconds <= self.scene_count * 60:
            raise ValueError("每镜时长应在 1 至 60 秒之间，请调整时长或镜头数")
        return self


class ShotChange(BaseModel):
    """An explicit non-destructive edit proposed by a director or the user."""

    model_config = ConfigDict(extra="forbid")
    scene_index: int = Field(ge=1, le=MAX_SHOTS)
    field: Literal["title", "description", "dialogue_or_voiceover", "caption", "shot_type",
                   "camera_movement", "ai_visual_prompt", "sfx", "duration"]
    value: str = Field(max_length=3000)


class GoalLimits(BaseModel):
    """Optional cumulative ceilings for a goal, including subsequent attempts."""
    model_config = ConfigDict(extra="forbid", strict=True)
    images: int | None = Field(default=None, ge=0, le=100000)
    videos: int | None = Field(default=None, ge=0, le=100000)
    video_fen: int | None = Field(default=None, ge=0, le=100_000_000)
    text_requests: int | None = Field(default=None, ge=0, le=10000)


class DirectorGoal(BaseModel):
    """The director can narrow an approved plan. Only a user can expand it."""
    model_config = ConfigDict(extra="forbid", strict=True)
    deliverable: Literal["steps", "manifest", "audition", "mp4"] = "steps"
    forbidden: list[Literal["generate_ref_images", "video_generation"]] = Field(default_factory=list, max_length=2)
    max_replans: int = Field(default=2, ge=0, le=2)
    require_review: bool = False
    require_frame_review: bool = False
    require_voice_review: bool = False
    allow_gaps: bool = False


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    nodes: list[str] = Field(max_length=len(STEPS))
    goal: DirectorGoal | None = None
    goal_limits: GoalLimits = Field(default_factory=GoalLimits)
    scene_indexes: list[int] = Field(default_factory=list, max_length=MAX_SHOTS)
    settings: Settings
    source_assets: list[CardID] = Field(default_factory=list, max_length=16)
    instruction: str = Field(default="", max_length=5000)
    message: str = Field(default="", max_length=4000)
    reply: str = Field(default="", max_length=5000)
    use_llm: bool = False
    real_images: bool = False
    real_video: bool = False
    video_choice: VideoChoice | None = None
    video_choices: dict[int, VideoChoice] = Field(default_factory=dict, max_length=MAX_SHOTS)
    video_budget_fen: int | None = Field(default=None, ge=1, le=100_000_000, strict=True)
    keep_existing_video: bool = False
    pad_short_video: bool = Field(default=False, strict=True)
    single_image_test: bool = False
    configure_frames: bool = False
    tail_only: bool = False
    local_speech: bool = False
    pause_after: str = ""
    resume_id: str = Field(default="", pattern=r"^(?:[a-f0-9]{32})?$")
    # The parent selection never changes. This filter applies to one dispatch only.
    resume_scenes: list[StrictInt] | None = Field(default=None, min_length=1, max_length=MAX_SHOTS)
    resume_nodes: list[str] | None = Field(default=None, min_length=1, max_length=len(STEPS))
    reuse_valid: bool = False
    export_mode: Literal["mock", "source", "narration", "music", "silent"] = "mock"
    export_resolution: Literal["auto", "480p", "720p", "1080p", "4k"] = "auto"
    export_enhance: bool = False
    changes: list[ShotChange] = Field(default_factory=list, max_length=120)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.goal:
            if set(self.goal.forbidden).intersection(self.nodes):
                raise ValueError("计划包含导演任务禁止的步骤，请重新规划")
            if self.goal.deliverable == "mp4" and self.export_mode == "mock" and not self.resume_id:
                raise ValueError("MP4 目标需要明确本地导出方式")
            if self.goal.deliverable == "manifest" and (self.export_mode != "mock" or
                    ("video_integration" not in self.nodes and not self.resume_id)):
                raise ValueError("剪辑清单目标需要包含清单合成，不能同时导出 MP4")
            if self.goal.deliverable == "audition" and not self.local_speech and not self.resume_id:
                raise ValueError("试听目标需要执行本地配音")
            if self.goal.require_review and self.goal.deliverable != "mp4":
                raise ValueError("人工审片停点只适用于本地 MP4 交付")
            if self.goal.require_frame_review and "video_generation" not in self.nodes and not self.resume_id:
                raise ValueError("参考帧审阅停点需要选择视频片段步骤")
            if self.goal.require_voice_review:
                if (self.goal.deliverable != "mp4" or not self.settings.voiceover or
                        ("video_integration" in self.nodes and self.export_mode != "narration")):
                    raise ValueError("旁白定版停点只适用于使用旁白的 MP4 交付")
                if "voiceover" in self.nodes and not self.local_speech:
                    raise ValueError("需要确认旁白定版，请启用本地 WAV 试听")
            if self.goal.allow_gaps and (self.goal.deliverable != "manifest" or
                    {"generate_ref_images", "video_generation"}.intersection(self.nodes)):
                raise ValueError("缺片占位仅适用于不生成媒体的剪辑清单")
        if self.source_assets and (len(set(self.source_assets)) != len(self.source_assets)
                or not self.nodes or set(self.nodes) - ancestors("asset_binding") or self.changes or self.reuse_valid):
            raise ValueError("从素材创作时请选择不重复的素材，只能重做文字和绑定步骤")
        if self.tail_only and (not self.reuse_valid or "generate_ref_images" not in self.nodes or
                               set(self.nodes) - {"asset_binding", "generate_ref_images"} or self.changes):
            raise ValueError("只补尾帧时需复用现有首帧，且不能同时重做分镜或运行其他步骤")
        if self.configure_frames and (self.nodes or self.changes or self.resume_id or self.use_llm):
            raise ValueError("仅调整参考帧设置时不能同时运行节点、修改分镜或调用模型")
        if self.single_image_test and (
            self.use_llm or self.real_video or self.settings.scene_count != 1 or
            self.settings.frame_mode != "first_frame_only" or self.settings.frame_overrides or
            set(self.nodes) - ancestors("generate_ref_images") or "generate_ref_images" not in self.nodes
        ):
            raise ValueError("单图测试只允许一镜首帧，不使用文本或视频模型")
        if set(self.nodes) - DEPS.keys() or len(set(self.nodes)) != len(self.nodes):
            raise ValueError("包含未知或重复的节点")
        self.nodes = [key for key in DEPS if key in self.nodes]
        if self.pause_after and self.pause_after not in self.nodes:
            raise ValueError("断点不在运行范围内")
        if any(i < 1 or i > self.settings.scene_count for i in self.scene_indexes):
            raise ValueError("镜头编号超出分镜范围")
        self.scene_indexes = sorted(set(self.scene_indexes))
        if self.resume_scenes is not None:
            if not self.resume_id:
                raise ValueError("按镜头继续需要原任务的检查点")
            chosen = set(self.resume_scenes)
            if (len(chosen) != len(self.resume_scenes) or min(chosen) < 1 or max(chosen) > self.settings.scene_count
                    or self.scene_indexes and not chosen.issubset(self.scene_indexes)):
                raise ValueError("请在原任务范围内选择不重复的镜号")
            self.resume_scenes = sorted(chosen)
        if self.resume_nodes is not None:
            selected = set(self.resume_nodes)
            if (not self.resume_scenes or len(selected) != len(self.resume_nodes)
                    or selected - set(self.nodes) or "storyboard" in selected
                    or any(BY_ID[key].scope != "scene" for key in selected)):
                raise ValueError("只可从当前任务中选择不重复的逐镜待办步骤（06–11）")
            self.resume_nodes = [key for key in DEPS if key in selected]
            if self.pause_after and self.pause_after not in selected:
                raise ValueError("断点必须在本轮所选的逐镜步骤内")
        if any(not 1 <= i <= self.settings.scene_count or (self.scene_indexes and i not in self.scene_indexes)
               for i in self.video_choices):
            raise ValueError("本次视频规格超出所选镜头范围")
        keys = {(change.scene_index, change.field) for change in self.changes}
        if any(i not in self.scene_indexes for i, _ in keys) or len(keys) != len(self.changes):
            raise ValueError("修改范围与选中的镜头不一致，或出现了重复的修改")
        if self.export_mode != "mock" and "video_integration" not in self.nodes:
            raise ValueError("导出本地成片时需包含成片合成步骤")
        if self.real_images and "generate_ref_images" not in self.nodes:
            raise ValueError("真实生图需选择参考帧步骤")
        if self.real_video and "video_generation" not in self.nodes:
            raise ValueError("真实视频需选择视频片段步骤")
        if self.local_speech and ("voiceover" not in self.nodes or not self.settings.voiceover):
            raise ValueError("本地语音需要开启旁白配音，并选择配音步骤")
        if self.changes and any(k in self.nodes for k in ancestors("storyboard")):
            raise ValueError("修改现有镜头时不能重建整份分镜")
        return self
