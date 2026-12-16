import type { Step } from "./Canvas"

export type FrameMode = "first_frame_only" | "first_last_frame"
export type FrameStrategy = FrameMode | "auto"
export type FrameOverrides = Record<number, FrameMode>
export type Resolution = "480p" | "720p" | "1080p" | "4k"
export type VideoChoice = { model: string; resolution: Resolution }
export type VideoCatalog = {
  models: Array<{
    id: string; label: string; preset: string; recommended: Resolution; resolutions: Resolution[]
    sample_fen?: Record<string, Partial<Record<Resolution, number>>>
  }>
  price_date?: string
  default_model: string
  default_resolution: Resolution
  default_resolutions: Resolution[]
  budget_fen: number | null
}
export type VideoQuote = VideoChoice & {
  duration: number
  request_duration?: number
  short?: boolean
  ratio: string
  size: string
  estimated_fen: number | null
  estimated_tokens: number | null
  price_date: string
}
export type VideoPlan = {
  items: Array<VideoQuote & { scene_index: number; mode: FrameMode; provisional: boolean }>
  estimated_fen: number | null
  budget_fen: number | null
  seconds: number
  request_seconds?: number
  price_date: string
  issues: string[]
}
export type VideoUsage = { task_id?: string; actual_size?: string; completion_tokens?: number; usage_fen?: number | null }
export type VideoTake = {
  scene_index: number
  video_url: string
  duration: number
  source_duration?: number
  clip_in?: number
  description: string
  size?: string
  source?: string
  video_spec?: VideoQuote
  generation_metadata?: VideoUsage
  version_id?: string
  version_number?: number
  frame_mode?: FrameMode
  asset_versions?: Array<{ id: string; name: string; version?: number }>
}
export type ShotInputs = {
  scene_index: number
  asset_names?: string[]
  reference_count?: number
  reference_inputs?: Array<{ key: string; labels: string[] }>
  text_only?: string[]
  binding_state?: "pending" | "planned" | "ready" | "missing"
  missing_elements?: string[]
}
export type FrameChoice = ShotInputs & {
  mode: FrameMode
  recommended: FrameMode
  count: number
  reason: string
  advice: string
  continuity_gaps?: string[]
  reuse_first_url?: string
}
export type ShotDesign = FrameChoice & {
  elements: string[]
  suggested: string[]
  binding_issues?: string[]
  asset_ids?: string[]
}
export type ElementItem = { id: string; name: string; description: string; kind: string; aliases?: string[] }
export const audioLabels = {
  narration: "旁白配音",
  music: "仅背景音乐",
  source: "保留原声",
  silent: "静音",
}
export type AudioMode = keyof typeof audioLabels
export type DesignValues = {
  duration_seconds: number
  scene_count: number
  ratio: string
  style: string
  audience: string
  audio_mode: AudioMode
}
export type DesignSources = Partial<Record<keyof DesignValues, "manual" | "ai" | "text" | "local">>
export type Settings = {
  user_request: string
  duration_seconds: number
  scene_count: number
  ratio: string
  voiceover: boolean
  audio_mode?: AudioMode
  music_key?: string
  music_name?: string
  design_sources?: DesignSources
  style?: string
  audience?: string
  requirements?: string
  frame_mode: FrameStrategy
  frame_overrides?: FrameOverrides
  video_config?: VideoChoice | null
  video_overrides?: Record<number, VideoChoice>
}
export type Plan = {
  revision: number
  resume_id?: string
  source_assets?: string[]
  settings: Settings
  nodes: string[]
  scene_indexes: number[]
  pause_after: string
  use_llm: boolean
  real_images?: boolean
  real_video?: boolean
  video_choice?: VideoChoice | null
  video_choices?: Record<number, VideoChoice>
  video_budget_fen?: number | null
  keep_existing_video?: boolean
  pad_short_video?: boolean
  export_resolution?: "auto" | Resolution
  export_enhance?: boolean
  single_image_test?: boolean
  configure_frames?: boolean
  tail_only?: boolean
  local_speech?: boolean
  message?: string
  instruction?: string
  reply?: string
  reuse_valid?: boolean
  export_mode?: "mock" | AudioMode
  changes?: Array<{ scene_index: number; field: string; value: string }>
}
export type Preview = {
  video_plan?: VideoPlan
  frame_plan?: Record<number, FrameChoice>
  binding_plan?: ShotInputs[]
  models: Record<string, string>
  models_revision?: string
  max_text_requests?: number | null
  planning_calls?: ModelCall[]
  plan: Plan
  errors: string[]
  scopes: Record<string, number[]>
  reused: Record<string, number[]>
  replaced: Record<string, number[]>
  invalidated: Record<string, number[]>
  images: number
  image_requests?: number | null
  videos: number
  real_media: boolean
  confirmation: string
}
export type Shot = {
  scene_index: number
  title: string
  duration: number
  description: string
  element_ids?: string[] | null
  first_frame_intent?: string
  last_frame_intent?: string
  motion_between_frames?: string
  frame_recommendation?: FrameMode | ""
  frame_reason?: string
}
export type CardData = {
  id: string
  kind: "role" | "style" | "object" | "scene"
  name: string
  look: string
  aliases?: string[]
  match_mode?: "auto" | "fixed"
  description: string
  variations?: string
  scene_indexes: number[]
  references: Array<{ key: string; view: string }>
  locked: boolean
}
export type AssetCard = CardData & { version: number; character_id: string; look_id: string }
export type DesignGuide = { key: string; parts: string[]; note: string }
export type ArtworkInput = { key: string; source: "guide" | "identity" | "card"; label: string; note: string }
export const assetKinds = { role: "角色", scene: "场景", object: "道具", style: "风格" } as const
export type AssetRequirement = {
  element_id: string
  name: string
  kind: CardData["kind"]
  status: "missing" | "draft" | "text" | "conflict" | "ready"
  scene_indexes: number[]
  card_ids: string[]
  matched_ids: string[]
  suggested_views: string[]
  conflicts: number[]
}
export type AssetClip = VideoUsage & {
  resolution?: Resolution
  video_choice?: VideoChoice | null
  estimate?: VideoQuote
  budget_fen?: number | null
  items: Array<{ id: string; name: string; version: number; category: string; images: string[] }>
  prompt: string
  model: string
  card_ids: string[]
  action: string
  duration: number
  ratio: string
  mute: boolean
  references: string[]
}
export type ClipPreview = AssetClip & {
  revision: number
  models_revision: string
  errors: string[]
  confirmation: string
  images: number
  videos: number
}
export const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, "") + "/studio"
export const referenceUrl = (projectId: string, key: string) =>
  apiBase + "/projects/" + projectId + "/images/" + key

export async function uploadImage(projectId: string, file: File): Promise<string> {
  if (file.size > 12 * 1024 * 1024) throw new Error("单张图片最多 12 MiB")
  const body = new FormData()
  body.set("file", file)
  const response = await fetch(apiBase + "/projects/" + projectId + "/images", { method: "POST", body })
  const data = await response.json().catch(() => null)
  if (!response.ok || !data?.key) throw new Error(data?.detail || "图片上传失败，请检查连接后重试。")
  return data.key
}
export type ModelCall = {
  purpose: string
  elapsed_ms: number
  input_tokens?: number
  output_tokens?: number
  total_tokens?: number
  failed?: boolean
}
export type StepLog = {
  model?: string
  calls?: ModelCall[]
  recovered_image?: string
  node: string
  agent: string
  duration_ms: number
  detail: string
  status: string
  run_id: string
  revision?: number
  scope?: number[]
}
export type Trace = {
  source_assets?: string[]
  entry: StepLog
  inputs: Record<string, unknown>
  settings: Settings
  instruction: string
  use_llm: boolean
  before: unknown
  after: unknown
}
export type TextOrigin = "local" | "model" | "manual" | "mixed"
export type Project = {
  origins?: Record<string, TextOrigin>
  element_catalog?: ElementItem[]
  shot_design?: ShotDesign[]
  memory: string[]
  review: {
    warnings: string[]
    total_warnings: number
    advice: string
    local_clips: number[]
    pending: string[]
  }
  assets: AssetCard[]
  artwork_parts?: Record<CardData["kind"], string[]>
  artwork_guides?: Record<string, DesignGuide[]>
  asset_plan?: AssetRequirement[]
  asset_clips?: Array<AssetClip & { video_url: string }>
  video_versions?: VideoTake[]
  artwork?: {
    card_id?: string
    kind?: "image" | "clip"
    name: string
    status: "running" | "failed" | "success"
    detail: string
  }
  artwork_candidates?: Array<{
    card_id: string
    source_label?: string
    inputs?: ArtworkInput[]
    version: number
    key: string
    view: string
    prompt: string
    model: string
  }>
  locks: Record<string, number[]>
  valid: Record<string, number[]>
  retained_first?: number[]
  id: string
  revision: number
  title: string
  settings: Settings
  status: Record<string, string>
  outputs: Record<string, unknown> & {
    storyboard?: Shot[]
    generate_ref_images?: Array<{
      scene_index: number
      first_frame_url: string
      last_frame_url?: string
      generation_metadata?: { prompts?: Record<string, string>; asset_reference_count?: number }
    }>
    video_generation?: VideoTake[]
    video_integration?: { video_key?: string; subtitle_key?: string; simulated: boolean; size?: string }
    voiceover?: Array<{ scene_index: number; audio_url: string; text: string }>
    subtitles?: Array<{ start: number; end: number; text: string }>
  }
  logs: StepLog[]
  history: Array<{ role: string; content: string; calls?: ModelCall[] }>
  run: {
    id?: string
    status: string
    active: string[]
    detail: string
    pending: string[]
    remaining?: Record<string, number[]>
    video_plan?: VideoPlan
    edited?: boolean
    plan: Plan
  } | null
}
export type Version = { revision: number; label: string; created: string }
export type Catalog = {
  video?: VideoCatalog
  supports_shot_design?: boolean
  projects: Array<{ id: string; title: string }>
  steps: Step[]
  llm_enabled: boolean
  can_configure: boolean
  models_revision: string
  text_model?: string
  media: { images: number; videos: number }
}

export async function call<T>(path: string, body?: unknown, confirmation?: string, modelsRevision?: string): Promise<T> {
  const response = await fetch(
    apiBase + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(confirmation ? { "X-Studio-Confirm": confirmation } : {}),
            ...(modelsRevision ? { "X-Studio-Models": modelsRevision } : {}),
          },
          body: JSON.stringify(body),
        }
  )
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    throw new Error(
      typeof data?.detail === "string"
        ? data.detail
        : data?.detail?.[0]?.msg || "工作台连接失败，请确认后端服务已启动"
    )
  }
  return data
}

export function upstream(steps: Step[], id: string): string[] {
  const deps = new Set([id])
  for (const step of steps.slice().reverse()) {
    if (deps.has(step.id)) step.deps.forEach((parent) => deps.add(parent))
  }
  return steps.filter((step) => deps.has(step.id)).map((step) => step.id)
}

// Only these steps can invoke a text model. Media and asset matching have their own providers.
export const textSteps = ["brief", "outline_gen", "story_gen", "key_elements", "storyboard"]

export function textOrigins(project: Project): Record<string, TextOrigin> {
  const origins: Record<string, TextOrigin> = {}
  for (const id of textSteps) {
    if (project.outputs[id] == null) continue
    const saved = project.origins?.[id]
    if (saved) {
      origins[id] = saved
      continue
    }
    // Older revisions recorded the model in execution logs. Never infer the origin
    // of an existing result from the next run's switch.
    const last = project.logs.filter((log) => log.node === id && log.status === "success").at(-1)
    if (last?.model || last?.calls?.length) origins[id] = "model"
    else if (last?.model === "") origins[id] = "local"
    else if (last && last.run_id === project.run?.id) origins[id] = project.run.plan.use_llm ? "model" : "local"
  }
  return origins
}
