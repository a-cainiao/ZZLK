import type { Step } from "./Canvas"

export type FrameMode = "first_frame_only" | "first_last_frame"
export type FrameStrategy = FrameMode | "auto"
export type FrameOverrides = Record<number, FrameMode>
export type Resolution = "480p" | "720p" | "1080p" | "4k"
export type VideoChoice = { model: string; resolution: Resolution }
export type FileIssue = {
  name: string
  label: string
  size: number
  status: "missing" | "changed" | "conflict" | "unavailable"
  sha256: string
  receipt: string
}
export type FileAudit = {
  revision: number
  count: number
  verified: number
  total_bytes: number
  unchecked: number
  over_limit: boolean
  issues: FileIssue[]
}
export type DeliveryCheck = {
  revision: number
  verdict: "unchecked" | "approved" | "rejected"
  ready: boolean
  receipt?: string
  segments?: number
  size?: string
  duration?: number
  captions?: number
  files: Array<{name: string; size: number; sha256: string; source: "export" | "timeline"}>
  checks: Array<{key: "movie" | "timeline" | "subtitles" | "archive" | "review"
    status: "passed" | "warning" | "failed"; detail: string}>
}
export const fileSize = (n: number) => n < 1024 ? n + " B" : n < 1024 ** 2
  ? (n / 1024).toFixed(1) + " KiB" : (n / 1024 ** 2).toFixed(1) + " MiB"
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
  review?: MediaDecision
  asset_clip_id?: string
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
  recovered_from?: string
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
  goal?: Goal | null
  goal_limits?: Limits
  revision: number
  resume_id?: string
  resume_scenes?: number[] | null
  resume_nodes?: string[] | null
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
export type SuppliedInputs = { generate_ref_images?: number[]; video_generation?: number[] }
export type Preview = {
  trial_available?: boolean
  trial_can_fill?: boolean
  trial_additions?: Record<string, number[]>
  trial_reason?: string
  missing_inputs?: Record<string, string[]>
  supplied?: SuppliedInputs
  after_pause?: Record<string, number[]>
  held?: Record<string, number[]>
  delivery?: Delivery
  return_to?: string
  mix?: Mix | null
  retry_revision?: number
  retry_voice?: {scene_index:number; text:string; available_seconds:number; required_seconds?:number
    suggested_length?:number; suggestion?:string} | null
  replaces_run?: {label: string; pending: string[]}
  feedback_revision?: number
  timeline_warning?: string
  goal?: GoalView | null
  budgets?: Budgets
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
  caption?: string
  dialogue_or_voiceover?: string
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
  clip_id?: string
  source?: "local"
  size?: string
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
export type ImportCandidates = (files: File[], cardIds: string[], match?: "missing" | "issues") => void
export type AssemblyItem = {
  clip_id: string; offset: number; duration: number; transition: "cut" | "fade"
  title: string; caption: string; narration: string
}
export type AssemblyDraft = {
  request: {revision: number; items: AssemblyItem[]; audio_mode: AudioMode; instruction: string}
  delivery?: Delivery
  settings: Settings; shots: Shot[]; clips: VideoTake[]; cuts: Cut[]
  duration: number; receipt: string; notes: string[]; issues: string[]
}
export type ClipPreview = AssetClip & {
  revision: number
  task_budget?: Budgets["goal"]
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
  provenance?: Provenance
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
export type VoiceTake = {
  scene_index: number; audio_url: string; text: string; duration: number; review?: MediaDecision
  version_id?: string; version_number?: number; source?: "recording" | "audition"
  recording_name?: string; recording_duration?: number
  wav_frames?: number
}
export type Project = {
  director_task?: DirectorTask
  auto_delivery?: AutoDelivery | null
  retry_targets?: Array<{node: string; scope: number[]; revision: number}>
  edit_decision?: {id: string; cuts: Cut[]; mix?: Mix | null}
  selections?: SavedSelection[]
  voice_approvals?: Record<string, MediaDecision>
  voice_versions?: VoiceTake[]
  recovered_frames?: Array<{scene_index: number; keys: string[]; operation: string; tail_only?: boolean}>
  reviews?: Array<MediaDecision & {target: string; scene_index: number}>
  origins?: Record<string, TextOrigin>
  element_catalog?: ElementItem[]
  shot_design?: ShotDesign[]
  memory: string[]
  memory_context?: Record<string, {scene_indexes: number[]; revision: number; source: "user"; forbidden?: string[]}>
  review: {
    warnings: string[]
    total_warnings: number
    advice: string
    local_clips: number[]
    unavailable_clips?: number[]
    review_ranges?: Record<number, [number, number][]>
    outdated_reviews?: number[]
    stale_references?: number[]
    repetition?: {
      total: number; checked: number; skipped: number[]; seconds: number
      items: Array<{position: number; scene_index: number; earlier: number[]; clip_in: number; end: number; seconds: number}>
    }
    narration_pending?: number[]
    recording_limits?: Record<number, number>
    voice_overruns?: number[]
    pending_receipts?: number[]
    missing_speech?: number[]
    music_issue?: string
    clip_matches?: Record<number, Array<{clip_id: string; reason: string; count: number}>>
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
      review?: MediaDecision
      first_frame_url: string
      last_frame_url?: string
      generation_metadata?: { prompts?: Record<string, string>; asset_reference_count?: number }
    }>
    video_generation?: VideoTake[]
    quality_check?: QualityCheck[]
    video_integration?: { video_key?: string; subtitle_key?: string; simulated: boolean; size?: string
      missing_shots?: number[]; mix?: Mix | null
      sha256?: string; review?: MediaDecision; timeline_hash?: string; duration?: number; audio_mode?: string }
    voiceover?: VoiceTake[]
    subtitles?: Array<{ scene_index: number; start: number; end: number; text: string }>
  }
  logs: StepLog[]
  history: Array<{ role: string; content: string; calls?: ModelCall[] }>
  run: {
    id?: string
    goal_id?: string
    status: string
    active: string[]
    detail: string
    pending: string[]
    remaining?: Record<string, number[]>
    supplied?: SuppliedInputs
    real_media?: boolean
    video_plan?: VideoPlan
    edited?: boolean
    plan: Plan
  } | null
}
export type Version = { revision: number; label: string; created: string }
export type Limits = Partial<Record<"images" | "videos" | "video_fen" | "text_requests", number | null>>
export type Budgets = Record<string, { limits: Limits; used: Required<Limits> & { unpriced?: number } }>
export type Goal = {
  deliverable: "steps" | "audition" | "manifest" | "mp4"
  forbidden?: string[]; max_replans?: number; require_review?: boolean; require_frame_review?: boolean
  require_voice_review?: boolean; allow_gaps?: boolean
}
export type GoalView = Goal & {
  label: string; criteria: string[]; blockers: string[]
  manifest_gaps?: number[]
  scopes: Record<string, number[]>; reused: Record<string, number[]>; deferred: Record<string, number[]>
}
export type AutoDelivery = {
  task_id: string; run_id: string; shots: number[]; steps: string[]; mode: AudioMode
  resolution: "auto" | Resolution; enhance: boolean; review: boolean; voice_review: boolean
  receipt: string; enabled: boolean; granted_at: number | null
}
export type RoundSelection = { task_id: string; revision: number; number: number }
export type TaskRound = {
  run_id: string; revision: number; scopes: Record<string, number[]>; reason?: string
  auto_delivery_revision?: number; pause_after?: string; blockers?: string[]
  deferred?: Record<string, number[]>
  held?: Record<string, number[]>; after_pause?: Record<string, number[]>; reused?: Record<string, number[]>
}
export type DirectorTask = GoalView & {
  rework?: {revision: number; note: string}
  export_mode?: AudioMode
  id: string; objective: string; start_revision: number; result_revision?: number
  status: string; detail: string; replans: number; allowed_nodes: string[]; scene_indexes: number[]
  attempts: TaskRound[]
  local_runs?: Array<{run_id: string; status: string; nodes: string[]; scene_indexes: number[]; revision: number
    detail: string; traces: Array<{node: string; revision: number}>}>
  delegations: Array<{id: string; role: string; round: number; node: string; input_revision: number; status: string
    scope: number[]; duration_ms?: number; revision?: number; detail?: string; resource: string; calls?: ModelCall[]}>
  findings: Array<{node: string; revision: number; detail: string; action: string; scope?: number[]; resolved?: number}>
  checks: Array<{node?: string; kind?: string; label: string; passed: boolean; scope?: number[]; missing?: number[]}>
}
export type Operation = {
  id: string; kind: string; step: string; scene: number; units: number; sent: number; status: string
  partial_first?: string
  external_id?: string; actual?: number | null; estimate?: number | null; note?: string
  request_digest: string; saved: number; created: number; job: string; goal: string
}
export type UsageReport = {budgets: Budgets; operations: Operation[]; queue: Array<{resource: string; running: number}>}
export type MediaDecision = {
  verdict: "approved" | "rejected" | "clear"; note: string; revision: number; sha256?: string
  content_seconds?: number
  ranges?: [number, number][]
}
export type QualityCheck = {
  scene_index: number; visual_check: string; file_status?: string; warnings?: string[]; checks: string[]
  samples?: number[]; ranges?: [number, number][]; size?: string; source_duration?: number; version_id?: string
}
export type Cut = {scene_index: number; version_id: string; clip_in: number; duration: number; transition: "cut" | "fade"; muted: boolean}
export type Mix = {source: number; narration: number; music: number; duck: boolean}
export type Delivery = {
  deliverable: "manifest" | "mp4"; audio: "auto" | "narration" | "source"; resolution: "auto" | Resolution
  require_review: boolean; require_voice_review: boolean; limits: Limits; instruction: string
}
export function deliveryLabel(request: Delivery) {
  if (request.deliverable === "manifest") return "剪辑清单"
  return [request.resolution === "auto" ? "本地 MP4" : request.resolution + " MP4",
    request.require_review && "人工审片", request.require_voice_review ? "旁白试听定版" :
    request.audio === "auto" ? "沿用声音设置" : audioLabels[request.audio]].filter(Boolean).join(" · ")
}
export type EditProposal = {
  revision: number; instruction: string; cuts: Cut[]; mix: Mix | null; simulated: boolean; manifest: boolean
  delivery?: Delivery
  mix_changes?: {before: Mix; muted: number[]; unmuted: number[]}
  relink_receipt?: string
  relinks?: Array<{position: number; scene_index: number; previous_version: number; version: number;
    previous_in: number; clip_in: number; end: number}>
  separation?: {
    seconds: number; review_again: number[]; receipt: string
    changes: Array<{position: number; scene_index: number; previous_in: number; clip_in: number; end: number}>
  }
  timing?: {original: number; target: number; minimum: number; protected_voices: number[]; reading_warnings: number[]}
  voice_fit?: {
    original: number; target: number; keep_duration: boolean; review_again: number[]; receipt: string
    changes: {position: number; scene_index: number; previous: number; duration: number}[]
  }
}
export type SavedSelection = {
  id: string; name: string; output: "script" | "clip"; card_ids: string[]; action: string; duration: number
  video_choice?: VideoChoice | null; cards: Array<{name: string; version: number; references: Array<{key:string;view:string}>}>
}
export type Adoption = {
  revision: number; clip_id: string; scene_index: number; offset: number; source: string; previous?: number
  delivery?: Delivery
  previous_url?: string; video_url: string; source_duration: number; size: string; end: number; receipt: string
  materials: Array<{name:string;version:number}>; invalidated: Record<string, number[]>
  edit_affected?: boolean; edit_issue?: string; sync_receipt?: string
  edit_changes?: Array<{position: number; previous_in: number; clip_in: number; end: number}>
}
export type ClipMatchRequest = {
  revision: number
  scene_indexes: number[]
  target: "missing" | "rejected" | "failed" | "issues"
  offset: number
  overrides: Array<{scene_index: number; offset: number; clip_id?: string | null}>
}
export type ClipMatches = {
  revision: number
  delivery?: Delivery
  target?: ClipMatchRequest["target"]
  request?: ClipMatchRequest
  adjustable?: number[]
  items: Array<Adoption & {reason: string; matched: number; cuts: Cut[]; issue?: string}>
  skipped: Array<{scene_index: number; reason: string}>
}
export type Provenance = {inputs: string; templates: Record<string, string>; files: Record<string, string | null>; models_revision: string}
export type TrialReference = {
  input_revision: number; revision: number; detail: string; output: unknown
  comparison: "same" | "changed" | "records" | "failed" | "unavailable"
  notes?: string[]
}
export type PlanTrial = {
  revision: number; settings: Settings; passed: boolean; instruction: string; blockers: string[]
  historical?: {round: number; start_revision: number; task_id: string; omitted: Record<string, number[]>}
  run_errors: string[]; added: Record<string, number[]>
  reused: Record<string, number[]>; held: Record<string, number[]>; after_pause: Record<string, number[]>
  deferred: Record<string, number[]>
  steps: Array<{node: string; agent: string; scope: number[]; status: "success" | "failed" | "blocked"
    inputs: unknown; output?: unknown; detail: string; duration_ms?: number; reference?: TrialReference}>
}
export type Trial = {id: string; revision: number; output: unknown; detail: string; duration_ms: number; blockers: string[]
  notes: string[]; input_revision: number; provenance: Provenance}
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
  const multipart = body instanceof FormData
  const response = await fetch(
    apiBase + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: {
            ...(!multipart && { "Content-Type": "application/json" }),
            ...(confirmation ? { "X-Studio-Confirm": confirmation } : {}),
            ...(modelsRevision ? { "X-Studio-Models": modelsRevision } : {}),
          },
          body: multipart ? body : JSON.stringify(body),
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

export function upstream(steps: Step[], id: string, blocked: string[] = []): string[] {
  const deps = new Set([id])
  for (const step of steps.slice().reverse()) {
    if (deps.has(step.id)) step.deps.forEach((parent) => {
      if (!blocked.includes(parent)) deps.add(parent)
    })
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
