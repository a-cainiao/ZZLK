export type HealthResponse = {
  status: string
  llm_provider: string
}

export type StageStatus = {
  stage: string
  status: "pending" | "running" | "success" | "failed" | "waiting_feedback" | "skipped"
  message: string
  retry_count: number
  metadata: Record<string, unknown>
}

export type QualityReport = {
  overall_score: number
  is_passed: boolean
  details: string
  failed_scene_indexes: number[]
}

export type RunWorkflowRequest = {
  user_request: string
}

export type RunWorkflowResponse = {
  run_id?: string
  final_video_url: string
  quality_report: QualityReport
  asset_library: {
    url?: string
    items?: Record<string, unknown>
  }
  stage_status: Record<string, StageStatus>
}

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api"

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`)

  if (!response.ok) {
    throw new Error(`Health check failed: ${response.status}`)
  }

  return response.json() as Promise<HealthResponse>
}

export async function runWorkflow(payload: RunWorkflowRequest): Promise<RunWorkflowResponse> {
  const response = await fetch(`${API_BASE_URL}/run`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  })

  if (!response.ok) {
    const message = await response.text()
    throw new Error(message || `Workflow run failed: ${response.status}`)
  }

  return response.json() as Promise<RunWorkflowResponse>
}

export { API_BASE_URL }
