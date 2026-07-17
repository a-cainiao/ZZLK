export type HealthResponse = {
  status: string
  llm_provider: string
  storage_provider?: string
  mysql?: {
    enabled: boolean
    status: string
    host?: string
    port?: number
    database?: string
    error?: string
  }
  redis?: {
    enabled: boolean
    status: string
    error?: string
  }
}

export type StageName =
  | "init"
  | "outline_gen"
  | "story_gen"
  | "storyboard"
  | "generate_ref_images"
  | "retry_loop"
  | "video_integration"
  | "asset_management"

export type StageStatus = {
  stage: StageName
  status: "pending" | "running" | "success" | "failed" | "waiting_feedback" | "skipped"
  message: string
  retry_count: number
  metadata: Record<string, unknown>
}

export type ProductionPlan = {
  title?: string
  style?: string
  target_platform?: string
  audience?: string
  objective?: string
  duration_seconds?: number | null
  video_ratio?: string
  resolution?: string
  language?: string
  requirements?: string[]
  negative_prompts?: string[]
  metadata?: Record<string, unknown>
}

export type AssetItem = {
  asset_id: string
  name: string
  type: "role" | "supporting_role" | "scene" | "object" | "style" | "audio" | "video" | "other"
  path?: string
  url?: string
  description?: string
  keywords?: string[]
  tags?: string[]
  fixed?: boolean
  metadata?: Record<string, unknown>
}

export type HumanFeedback = {
  stage: StageName
  instruction: string
  scene_indexes?: number[]
  attachments?: AssetItem[]
  metadata?: Record<string, unknown>
}

export type StageModelConfig = {
  provider?: "mock" | "openai" | "dashscope" | "volcengine" | "kimi" | null
  model?: string | null
  base_url?: string | null
  api_key?: string | null
  temperature?: number | null
  max_tokens?: number | null
  image_model?: string | null
  video_model?: string | null
  metadata?: Record<string, unknown>
}

export type KeyElement = {
  type: "role" | "scene" | "object"
  name: string
  description: string
  keywords?: string[]
}

export type StoryboardScene = {
  scene_index: number
  title?: string
  scene?: string
  description: string
  duration: number
  shot_type: string
  camera_movement: string
  visual_action?: string
  ai_visual_prompt?: string
  dialogue_or_voiceover?: string
  sfx?: string
  caption?: string
  post_production_notes?: string
  editing_note?: string
  requirements?: string[]
}

export type ReferenceImageSet = {
  scene_index: number
  description?: string
  first_frame_url?: string | null
  last_frame_url?: string | null
  reference_urls: string[]
  matched_elements?: string[]
  matched_assets?: Array<Record<string, unknown>>
  keywords?: string[]
}

export type VideoSegment = {
  scene_index: number
  video_url: string
  description: string
  duration: number
  last_frame_url?: string | null
  reference_urls?: string[]
  retry_count?: number
  generation_metadata?: Record<string, unknown>
}

export type QualityReport = {
  overall_score: number
  is_passed: boolean
  details: string
  failed_scene_indexes: number[]
}

export type RunWorkflowRequest = {
  user_request: string
  production_plan?: ProductionPlan
  common_video_requirements?: string[]
  asset_library_path?: string
  uploaded_assets?: AssetItem[]
  human_feedback?: HumanFeedback[]
  model_configs?: Partial<Record<StageName, StageModelConfig>>
  resume_from_stage?: StageName | null
  target_scene_indexes?: number[]
}

export type RunWorkflowResponse = {
  run_id?: string
  user_request?: string
  production_plan?: ProductionPlan
  common_video_requirements?: string[]
  available_assets?: AssetItem[]
  human_feedback?: HumanFeedback[]
  model_configs?: Partial<Record<StageName, StageModelConfig>>
  outline?: string
  story?: string
  key_elements?: KeyElement[]
  storyboard?: StoryboardScene[]
  reference_images?: ReferenceImageSet[]
  video_segments?: VideoSegment[]
  final_video_url: string
  quality_report: QualityReport
  asset_library: {
    url?: string
    items?: Record<string, unknown>
  }
  stage_status: Record<string, StageStatus>
}

export type RegisterAssetsRequest = {
  asset_library_path?: string
  uploaded_assets?: AssetItem[]
}

export type RegisterAssetsResponse = {
  assets: AssetItem[]
  count: number
}

export type RerunStageRequest = {
  state: RunWorkflowResponse | Record<string, unknown>
  stage: StageName
  human_feedback?: HumanFeedback[]
  target_scene_indexes?: number[]
  model_configs?: Partial<Record<StageName, StageModelConfig>>
  state_patch?: Record<string, unknown>
  stage_input?: Record<string, unknown>
}

export type RunStageRequest = {
  state: RunWorkflowResponse | RunWorkflowRequest | Record<string, unknown>
  stage: StageName
  human_feedback?: HumanFeedback[]
  target_scene_indexes?: number[]
  model_configs?: Partial<Record<StageName, StageModelConfig>>
  state_patch?: Record<string, unknown>
  stage_input?: Record<string, unknown>
}

export type CancelRunResponse = {
  status: "not_found" | "already_completed" | "cancel_requested"
  run_id: string
}

export type GraphParameterResponse = {
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  code: number
  msg: string
}

export type StreamWorkflowEvent = {
  event?: string
  raw: string
  data: unknown
}

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api"

async function parseJsonResponse<T>(response: Response, fallbackMessage: string): Promise<T> {
  const text = await response.text()
  const payload = text ? safeJsonParse(text) : null

  if (!response.ok) {
    const detail =
      payload && typeof payload === "object" && "detail" in payload
        ? String((payload as { detail: unknown }).detail)
        : text
    throw new Error(detail || `${fallbackMessage}: ${response.status}`)
  }

  return (payload ?? {}) as T
}

function safeJsonParse(value: string): unknown {
  try {
    return JSON.parse(value)
  } catch {
    return null
  }
}

function buildHeaders(runId?: string): HeadersInit {
  return {
    "Content-Type": "application/json",
    ...(runId ? { "x-run-id": runId } : {}),
  }
}

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`)
  return parseJsonResponse<HealthResponse>(response, "Health check failed")
}

export async function getGraphParameter(): Promise<GraphParameterResponse> {
  const response = await fetch(`${API_BASE_URL}/graph_parameter`)
  return parseJsonResponse<GraphParameterResponse>(response, "Graph parameter request failed")
}

export async function runWorkflow(payload: RunWorkflowRequest, runId?: string): Promise<RunWorkflowResponse> {
  const response = await fetch(`${API_BASE_URL}/run`, {
    method: "POST",
    headers: buildHeaders(runId),
    body: JSON.stringify(payload),
  })

  return parseJsonResponse<RunWorkflowResponse>(response, "Workflow run failed")
}

export async function streamWorkflow(
  payload: RunWorkflowRequest,
  onEvent: (event: StreamWorkflowEvent) => void,
  runId?: string,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/stream_run`, {
    method: "POST",
    headers: buildHeaders(runId),
    body: JSON.stringify(payload),
    signal,
  })

  if (!response.ok || !response.body) {
    await parseJsonResponse(response, "Stream workflow failed")
    return
  }

  await readEventStream(response, onEvent)
}

export async function streamRunStage(
  payload: RunStageRequest,
  onEvent: (event: StreamWorkflowEvent) => void,
  runId?: string,
  signal?: AbortSignal,
): Promise<RunWorkflowResponse | null> {
  const response = await fetch(`${API_BASE_URL}/stream_run_stage`, {
    method: "POST",
    headers: buildHeaders(runId),
    body: JSON.stringify(payload),
    signal,
  })

  if (!response.ok || !response.body) {
    await parseJsonResponse(response, "Stream single stage run failed")
    return null
  }

  let finalResult: RunWorkflowResponse | null = null
  await readEventStream(response, (event) => {
    onEvent(event)
    if (event.event === "stage_complete" && isRecord(event.data)) {
      const result = event.data.result
      if (isRecord(result)) {
        finalResult = result as RunWorkflowResponse
      }
    }
    if (event.event === "stage_error" && isRecord(event.data)) {
      const result = event.data.result
      if (isRecord(result)) {
        finalResult = result as RunWorkflowResponse
      }
    }
  })

  return finalResult
}

async function readEventStream(response: Response, onEvent: (event: StreamWorkflowEvent) => void): Promise<void> {
  if (!response.body) {
    return
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  while (true) {
    const { done, value } = await reader.read()
    if (done) {
      break
    }
    buffer += decoder.decode(value, { stream: true })
    const chunks = buffer.split("\n\n")
    buffer = chunks.pop() ?? ""

    for (const chunk of chunks) {
      const eventName = chunk
        .split("\n")
        .find((line) => line.startsWith("event:"))
        ?.replace(/^event:\s*/, "")
      const dataLine = chunk
        .split("\n")
        .find((line) => line.startsWith("data:"))
        ?.replace(/^data:\s*/, "")
      if (!dataLine) {
        continue
      }
      onEvent({ event: eventName, raw: dataLine, data: safeJsonParse(dataLine) ?? dataLine })
    }
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

export async function cancelRun(runId: string): Promise<CancelRunResponse> {
  const response = await fetch(`${API_BASE_URL}/cancel/${encodeURIComponent(runId)}`, {
    method: "POST",
  })
  return parseJsonResponse<CancelRunResponse>(response, "Cancel run failed")
}

export async function rerunStage(payload: RerunStageRequest, runId?: string): Promise<RunWorkflowResponse> {
  const response = await fetch(`${API_BASE_URL}/rerun_stage`, {
    method: "POST",
    headers: buildHeaders(runId),
    body: JSON.stringify(payload),
  })

  return parseJsonResponse<RunWorkflowResponse>(response, "Stage rerun failed")
}

export async function runStage(payload: RunStageRequest, runId?: string): Promise<RunWorkflowResponse> {
  const response = await fetch(`${API_BASE_URL}/run_stage`, {
    method: "POST",
    headers: buildHeaders(runId),
    body: JSON.stringify(payload),
  })

  return parseJsonResponse<RunWorkflowResponse>(response, "Single stage run failed")
}

export async function registerAssets(payload: RegisterAssetsRequest): Promise<RegisterAssetsResponse> {
  const response = await fetch(`${API_BASE_URL}/assets/register`, {
    method: "POST",
    headers: buildHeaders(),
    body: JSON.stringify(payload),
  })

  return parseJsonResponse<RegisterAssetsResponse>(response, "Asset register failed")
}

export { API_BASE_URL }
