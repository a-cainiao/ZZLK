import { useEffect, useMemo, useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import {
  Activity,
  CheckCircle2,
  Circle,
  ClipboardList,
  FileJson,
  FolderSearch,
  HeartPulse,
  Loader2,
  Play,
  RefreshCcw,
  RotateCcw,
  Square,
  Video,
  XCircle,
} from "lucide-react"

import {
  cancelRun,
  getGraphParameter,
  getHealth,
  registerAssets,
  rerunStage,
  runStage,
  runWorkflow,
  streamWorkflow,
  type AssetItem,
  type HumanFeedback,
  type RunWorkflowRequest,
  type RunWorkflowResponse,
  type StageModelConfig,
  type StageName,
  type StageStatus,
  type StreamWorkflowEvent,
} from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Progress } from "@/components/ui/progress"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { useWorkflowStore } from "@/stores/workflow-store"

const workflowStages: Array<{ key: StageName; label: string }> = [
  { key: "script_gen", label: "剧本" },
  { key: "extract_elements", label: "元素" },
  { key: "storyboard", label: "分镜" },
  { key: "generate_ref_images", label: "参考图" },
  { key: "retry_loop", label: "视频片段" },
  { key: "video_integration", label: "整合" },
  { key: "asset_management", label: "素材库" },
]

const rerunnableStages = workflowStages

const statusLabel: Record<StageStatus["status"], string> = {
  pending: "待处理",
  running: "运行中",
  success: "完成",
  failed: "失败",
  waiting_feedback: "待反馈",
  skipped: "跳过",
}

export function HomePage() {
  const [activeRunId, setActiveRunId] = useState("")
  const [streamEvents, setStreamEvents] = useState<StreamWorkflowEvent[]>([])
  const [streamAbortController, setStreamAbortController] = useState<AbortController | null>(null)
  const [stageModelProvider, setStageModelProvider] = useState("")
  const [stageModelName, setStageModelName] = useState("")
  const [stageTemperature, setStageTemperature] = useState("")
  const [stageImageModel, setStageImageModel] = useState("")
  const [stageVideoModel, setStageVideoModel] = useState("")
  const [scriptDraft, setScriptDraft] = useState("")
  const [stageRequestDraft, setStageRequestDraft] = useState("")
  const [stageScriptInput, setStageScriptInput] = useState("")

  const draftRequest = useWorkflowStore((state) => state.draftRequest)
  const productionPlan = useWorkflowStore((state) => state.productionPlan)
  const commonRequirementsText = useWorkflowStore((state) => state.commonRequirementsText)
  const assetLibraryPath = useWorkflowStore((state) => state.assetLibraryPath)
  const uploadedAssets = useWorkflowStore((state) => state.uploadedAssets)
  const feedbackStage = useWorkflowStore((state) => state.feedbackStage)
  const feedbackInstruction = useWorkflowStore((state) => state.feedbackInstruction)
  const targetSceneIndexesText = useWorkflowStore((state) => state.targetSceneIndexesText)
  const lastRunResult = useWorkflowStore((state) => state.lastRunResult)
  const setDraftRequest = useWorkflowStore((state) => state.setDraftRequest)
  const setProductionPlanField = useWorkflowStore((state) => state.setProductionPlanField)
  const setCommonRequirementsText = useWorkflowStore((state) => state.setCommonRequirementsText)
  const setAssetLibraryPath = useWorkflowStore((state) => state.setAssetLibraryPath)
  const setUploadedAssets = useWorkflowStore((state) => state.setUploadedAssets)
  const setFeedbackStage = useWorkflowStore((state) => state.setFeedbackStage)
  const setFeedbackInstruction = useWorkflowStore((state) => state.setFeedbackInstruction)
  const setTargetSceneIndexesText = useWorkflowStore((state) => state.setTargetSceneIndexesText)
  const setLastRunResult = useWorkflowStore((state) => state.setLastRunResult)

  const healthQuery = useQuery({
    queryKey: ["backend-health"],
    queryFn: getHealth,
  })

  const graphParameterQuery = useQuery({
    queryKey: ["graph-parameter"],
    queryFn: getGraphParameter,
  })

  const requestPayload = useMemo(
    () =>
      buildRunPayload({
        userRequest: draftRequest,
        productionPlan,
        commonRequirementsText,
        assetLibraryPath,
        uploadedAssets,
      }),
    [assetLibraryPath, commonRequirementsText, draftRequest, productionPlan, uploadedAssets],
  )

  const runMutation = useMutation({
    mutationFn: ({ payload, runId }: { payload: RunWorkflowRequest; runId: string }) => runWorkflow(payload, runId),
    onSuccess: (result) => {
      setLastRunResult(result)
    },
    onSettled: () => {
      setActiveRunId("")
    },
  })

  const streamMutation = useMutation({
    mutationFn: async ({ payload, runId, controller }: { payload: RunWorkflowRequest; runId: string; controller: AbortController }) => {
      await streamWorkflow(
        payload,
        (event) => setStreamEvents((events) => [...events.slice(-19), event]),
        runId,
        controller.signal,
      )
    },
    onSettled: () => {
      setStreamAbortController(null)
    },
  })

  const registerMutation = useMutation({
    mutationFn: registerAssets,
    onSuccess: (result) => {
      setUploadedAssets(result.assets)
    },
  })

  const rerunMutation = useMutation({
    mutationFn: ({ runId, statePatch }: { runId: string; statePatch: Record<string, unknown> }) =>
      rerunStage(
        {
          state: lastRunResult as RunWorkflowResponse,
          stage: feedbackStage,
          human_feedback: buildFeedback(feedbackStage, feedbackInstruction, targetSceneIndexesText, uploadedAssets),
          target_scene_indexes: parseSceneIndexes(targetSceneIndexesText),
          model_configs: buildStageModelConfigs(feedbackStage, {
            provider: stageModelProvider,
            model: stageModelName,
            temperature: stageTemperature,
            imageModel: stageImageModel,
            videoModel: stageVideoModel,
          }),
          state_patch: statePatch,
          stage_input: buildStageInput(feedbackStage, stageRequestDraft, stageScriptInput, requestPayload),
        },
        runId,
      ),
    onSuccess: (result) => {
      setLastRunResult(result)
    },
    onSettled: () => {
      setActiveRunId("")
    },
  })

  const singleStageMutation = useMutation({
    mutationFn: ({ stage, runId, statePatch }: { stage: StageName; runId: string; statePatch: Record<string, unknown> }) =>
      runStage(
        {
          state: lastRunResult ?? requestPayload,
          stage,
          human_feedback: buildFeedback(stage, feedbackInstruction, targetSceneIndexesText, uploadedAssets),
          target_scene_indexes: parseSceneIndexes(targetSceneIndexesText),
          model_configs: buildStageModelConfigs(stage, {
            provider: stageModelProvider,
            model: stageModelName,
            temperature: stageTemperature,
            imageModel: stageImageModel,
            videoModel: stageVideoModel,
          }),
          state_patch: statePatch,
          stage_input: buildStageInput(stage, stageRequestDraft, stageScriptInput, requestPayload),
        },
        runId,
      ),
    onSuccess: (result) => {
      setLastRunResult(result)
    },
    onSettled: () => {
      setActiveRunId("")
    },
  })

  const cancelMutation = useMutation({
    mutationFn: cancelRun,
  })

  const currentResult = runMutation.data ?? rerunMutation.data ?? singleStageMutation.data ?? lastRunResult
  const currentError =
    runMutation.error ?? rerunMutation.error ?? singleStageMutation.error ?? registerMutation.error ?? streamMutation.error ?? cancelMutation.error
  const completedCount = workflowStages.filter((stage) => currentResult?.stage_status?.[stage.key]?.status === "success").length
  const progressValue = runMutation.isPending || rerunMutation.isPending || singleStageMutation.isPending
    ? Math.max(12, Math.round((completedCount / workflowStages.length) * 100))
    : currentResult
      ? Math.round((completedCount / workflowStages.length) * 100)
      : 0

  useEffect(() => {
    setScriptDraft(currentResult?.script ?? "")
  }, [currentResult?.script])

  useEffect(() => {
    setStageRequestDraft((value) => value || draftRequest)
  }, [draftRequest])

  useEffect(() => {
    setStageScriptInput((value) => value || currentResult?.script || scriptDraft)
  }, [currentResult?.script, scriptDraft])

  const healthLabel = useMemo(() => {
    if (healthQuery.isLoading) {
      return "检查中"
    }
    if (healthQuery.data?.status === "ok") {
      return `已连接 · ${healthQuery.data.llm_provider}`
    }
    return "未连接"
  }, [healthQuery.data?.llm_provider, healthQuery.data?.status, healthQuery.isLoading])

  const isBusy = runMutation.isPending || rerunMutation.isPending || singleStageMutation.isPending

  function handleRunWorkflow() {
    const runId = createRunId()
    setActiveRunId(runId)
    runMutation.mutate({ payload: requestPayload, runId })
  }

  function handleStreamWorkflow() {
    const runId = createRunId()
    const controller = new AbortController()
    setStreamEvents([])
    setStreamAbortController(controller)
    streamMutation.mutate({ payload: requestPayload, runId, controller })
  }

  function handleCancel() {
    if (activeRunId) {
      cancelMutation.mutate(activeRunId)
    }
    if (streamAbortController) {
      streamAbortController.abort()
    }
  }

  function handleRegisterAssets() {
    registerMutation.mutate({
      asset_library_path: assetLibraryPath,
      uploaded_assets: [],
    })
  }

  function handleRerunStage() {
    if (!lastRunResult) {
      return
    }
    const runId = createRunId()
    setActiveRunId(runId)
    rerunMutation.mutate({ runId, statePatch: buildStatePatch(currentResult, scriptDraft) })
  }

  function handleRunSingleStage(stage: StageName = feedbackStage) {
    const runId = createRunId()
    setActiveRunId(runId)
    singleStageMutation.mutate({ stage, runId, statePatch: buildStatePatch(currentResult, scriptDraft) })
  }

  function handleContinueNextStage() {
    const nextStage = getNextStage(feedbackStage)
    if (!nextStage) {
      return
    }
    handleRunSingleStage(nextStage)
  }

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b bg-background/95">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-4 px-5 sm:px-8">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-md bg-primary text-primary-foreground">
              <Video aria-hidden="true" />
            </div>
            <div className="flex flex-col">
              <span className="text-sm font-semibold leading-5">Video Agent Workflow</span>
              <span className="text-xs text-muted-foreground">多 Agent 视频生产控制台</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" onClick={() => void healthQuery.refetch()}>
              <HeartPulse data-icon="inline-start" />
              健康检查
            </Button>
            <Badge variant={healthQuery.data?.status === "ok" ? "secondary" : "outline"}>{healthLabel}</Badge>
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-7xl gap-6 px-5 py-8 sm:px-8 lg:grid-cols-[0.95fr_1.05fr]">
        <section className="flex flex-col gap-6">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ClipboardList aria-hidden="true" />
                任务输入
              </CardTitle>
              <CardDescription>提交到后端 `/run` 的完整 GraphInput。</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-5">
              <div className="grid gap-2">
                <Label htmlFor="draft-request">创作需求</Label>
                <Textarea
                  id="draft-request"
                  className="min-h-28 resize-y"
                  value={draftRequest}
                  onChange={(event) => setDraftRequest(event.target.value)}
                />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <FieldInput label="标题" value={productionPlan.title} onChange={(value) => setProductionPlanField("title", value)} />
                <FieldInput label="风格" value={productionPlan.style} onChange={(value) => setProductionPlanField("style", value)} />
                <FieldInput
                  label="平台"
                  value={productionPlan.target_platform}
                  onChange={(value) => setProductionPlanField("target_platform", value)}
                />
                <FieldInput
                  label="受众"
                  value={productionPlan.audience}
                  onChange={(value) => setProductionPlanField("audience", value)}
                />
                <FieldInput
                  label="目标"
                  value={productionPlan.objective}
                  onChange={(value) => setProductionPlanField("objective", value)}
                />
                <FieldInput
                  label="时长秒"
                  inputMode="numeric"
                  value={productionPlan.duration_seconds}
                  onChange={(value) => setProductionPlanField("duration_seconds", value)}
                />
                <FieldInput
                  label="画幅"
                  value={productionPlan.video_ratio}
                  onChange={(value) => setProductionPlanField("video_ratio", value)}
                />
                <FieldInput
                  label="分辨率"
                  value={productionPlan.resolution}
                  onChange={(value) => setProductionPlanField("resolution", value)}
                />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <TextAreaField
                  label="制作要求"
                  value={productionPlan.requirementsText}
                  onChange={(value) => setProductionPlanField("requirementsText", value)}
                />
                <TextAreaField
                  label="负向要求"
                  value={productionPlan.negativePromptsText}
                  onChange={(value) => setProductionPlanField("negativePromptsText", value)}
                />
              </div>

              <TextAreaField label="通用视频要求" value={commonRequirementsText} onChange={setCommonRequirementsText} />

              <div className="flex flex-col gap-3 sm:flex-row">
                <Button disabled={isBusy || !draftRequest.trim()} onClick={handleRunWorkflow}>
                  {runMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}
                  运行完整工作流
                </Button>
                <Button variant="outline" disabled={streamMutation.isPending || !draftRequest.trim()} onClick={handleStreamWorkflow}>
                  {streamMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Activity data-icon="inline-start" />}
                  流式检查
                </Button>
                <Button variant="outline" disabled={!activeRunId && !streamAbortController} onClick={handleCancel}>
                  <Square data-icon="inline-start" />
                  取消
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <FolderSearch aria-hidden="true" />
                素材库
              </CardTitle>
              <CardDescription>调用 `/assets/register` 预览素材，并随任务提交给工作流。</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid gap-2">
                <Label htmlFor="asset-library-path">素材库目录或 manifest</Label>
                <Input
                  id="asset-library-path"
                  placeholder="assets/my_library 或 assets/manifest.json"
                  value={assetLibraryPath}
                  onChange={(event) => setAssetLibraryPath(event.target.value)}
                />
              </div>
              <div className="flex items-center gap-3">
                <Button variant="outline" disabled={registerMutation.isPending} onClick={handleRegisterAssets}>
                  {registerMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <RefreshCcw data-icon="inline-start" />}
                  注册/预览素材
                </Button>
                <Badge variant="outline">{uploadedAssets.length} 个素材</Badge>
              </div>
              <AssetList assets={uploadedAssets} />
            </CardContent>
          </Card>
        </section>

        <section className="flex flex-col gap-6">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Activity aria-hidden="true" />
                工作流状态
              </CardTitle>
              <CardDescription>来自 `/run` 或 `/rerun_stage` 的阶段状态。</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-5">
              <div className="flex items-center justify-between text-sm">
                <span className="font-medium">整体进度</span>
                <span className="text-muted-foreground">{completedCount} / {workflowStages.length}</span>
              </div>
              <Progress value={progressValue} />

              <div className="grid gap-3">
                {workflowStages.map((stage, index) => (
                  <StageRow key={stage.key} index={index} label={stage.label} status={currentResult?.stage_status?.[stage.key]} />
                ))}
              </div>

              {activeRunId ? (
                <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                  当前 Run ID: <span className="font-medium text-foreground">{activeRunId}</span>
                </div>
              ) : null}

              <StatusMessage error={currentError} cancelStatus={cancelMutation.data?.status} />
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <RotateCcw aria-hidden="true" />
                单节点控制
              </CardTitle>
              <CardDescription>先运行一个节点，按反馈重跑，或编辑产物后继续下一节点。</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid gap-4 sm:grid-cols-[0.75fr_1fr]">
                <div className="grid gap-2">
                  <Label htmlFor="feedback-stage">节点</Label>
                  <select
                    id="feedback-stage"
                    className="h-9 rounded-md border bg-background px-3 text-sm"
                    value={feedbackStage}
                    onChange={(event) => setFeedbackStage(event.target.value as StageName)}
                  >
                    {rerunnableStages.map((stage) => (
                      <option key={stage.key} value={stage.key}>
                        {stage.label}
                      </option>
                    ))}
                  </select>
                </div>
                <FieldInput label="目标分镜" value={targetSceneIndexesText} onChange={setTargetSceneIndexesText} placeholder="例如 1,3" />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <TextAreaField
                  label="节点创作需求"
                  value={stageRequestDraft}
                  onChange={setStageRequestDraft}
                />
                <TextAreaField
                  label="上游文本/剧本输入"
                  value={stageScriptInput}
                  onChange={setStageScriptInput}
                />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="grid gap-2">
                  <Label htmlFor="stage-model-provider">模型供应商</Label>
                  <select
                    id="stage-model-provider"
                    className="h-9 rounded-md border bg-background px-3 text-sm"
                    value={stageModelProvider}
                    onChange={(event) => setStageModelProvider(event.target.value)}
                  >
                    <option value="">使用默认</option>
                    <option value="mock">mock</option>
                    <option value="volcengine">volcengine</option>
                    <option value="openai">openai</option>
                    <option value="dashscope">阿里百炼 / DashScope</option>
                    <option value="kimi">kimi</option>
                  </select>
                </div>
                <FieldInput label="LLM 模型" value={stageModelName} onChange={setStageModelName} placeholder="留空使用 .env 默认" />
                <FieldInput label="温度" inputMode="decimal" value={stageTemperature} onChange={setStageTemperature} placeholder="例如 0.4" />
                <FieldInput label="图片模型" value={stageImageModel} onChange={setStageImageModel} placeholder="参考图节点使用" />
                <FieldInput label="视频模型" value={stageVideoModel} onChange={setStageVideoModel} placeholder="视频片段节点使用" />
              </div>

              <TextAreaField label="人工反馈指令" value={feedbackInstruction} onChange={setFeedbackInstruction} />

              {currentResult?.script || scriptDraft ? (
                <TextAreaField label="剧本草稿" value={scriptDraft} onChange={setScriptDraft} />
              ) : null}

              <div className="flex flex-col gap-3 sm:flex-row">
                <Button variant="outline" disabled={isBusy} onClick={() => handleRunSingleStage()}>
                  {singleStageMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}
                  只运行该节点
                </Button>
                <Button variant="outline" disabled={isBusy || !getNextStage(feedbackStage)} onClick={handleContinueNextStage}>
                  <Play data-icon="inline-start" />
                  用当前编辑继续下一节点
                </Button>
                <Button variant="outline" disabled={!lastRunResult || isBusy} onClick={handleRerunStage}>
                  {rerunMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <RotateCcw data-icon="inline-start" />}
                  从该节点跑到结束
                </Button>
              </div>
            </CardContent>
          </Card>

          <RunResultPanel result={currentResult} isPending={isBusy} />

          <Tabs defaultValue="details" className="w-full">
            <TabsList>
              <TabsTrigger value="details">详情</TabsTrigger>
              <TabsTrigger value="stream">流式事件</TabsTrigger>
              <TabsTrigger value="schema">Schema</TabsTrigger>
            </TabsList>
            <TabsContent value="details">
              <JsonPanel title="运行状态快照" value={currentResult ?? requestPayload} />
            </TabsContent>
            <TabsContent value="stream">
              <JsonPanel title="stream_run 事件" value={streamEvents.map((event) => event.data)} />
            </TabsContent>
            <TabsContent value="schema">
              <JsonPanel title="后端 graph_parameter" value={graphParameterQuery.data ?? { loading: graphParameterQuery.isLoading }} />
            </TabsContent>
          </Tabs>
        </section>
      </main>
    </div>
  )
}

function FieldInput({
  label,
  value,
  onChange,
  inputMode,
  placeholder,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  inputMode?: React.HTMLAttributes<HTMLInputElement>["inputMode"]
  placeholder?: string
}) {
  const id = `field-${label}`
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} inputMode={inputMode} placeholder={placeholder} value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  )
}

function TextAreaField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  const id = `textarea-${label}`
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Textarea id={id} className="min-h-24 resize-y" value={value} onChange={(event) => onChange(event.target.value)} />
    </div>
  )
}

function StageRow({ index, label, status }: { index: number; label: string; status?: StageStatus }) {
  const icon = status?.status === "success"
    ? <CheckCircle2 aria-label="完成" className="text-primary" />
    : status?.status === "failed"
      ? <XCircle aria-label="失败" className="text-destructive" />
      : <Circle aria-label="待处理" className="text-muted-foreground" />

  return (
    <div className="flex items-center justify-between rounded-md border bg-background px-3 py-3">
      <div className="flex min-w-0 items-center gap-3">
        <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-accent text-xs font-semibold text-accent-foreground">
          {index + 1}
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{label}</p>
          <p className="truncate text-xs text-muted-foreground">{status?.message || "等待后端返回状态"}</p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Badge variant={status?.status === "success" ? "secondary" : "outline"}>{status ? statusLabel[status.status] : "待处理"}</Badge>
        {icon}
      </div>
    </div>
  )
}

function AssetList({ assets }: { assets: AssetItem[] }) {
  if (assets.length === 0) {
    return <p className="rounded-md border bg-muted/40 px-3 py-3 text-sm text-muted-foreground">尚未注册素材。</p>
  }

  return (
    <div className="max-h-56 overflow-auto rounded-md border">
      {assets.map((asset) => (
        <div key={asset.asset_id} className="flex items-start justify-between gap-3 border-b px-3 py-3 last:border-b-0">
          <div className="min-w-0">
            <p className="truncate text-sm font-medium">{asset.name}</p>
            <p className="truncate text-xs text-muted-foreground">{asset.path || asset.url || asset.description || asset.asset_id}</p>
          </div>
          <Badge variant="outline">{asset.type}</Badge>
        </div>
      ))}
    </div>
  )
}

function RunResultPanel({ result, isPending }: { result?: RunWorkflowResponse | null; isPending: boolean }) {
  if (!result && !isPending) {
    return null
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>运行结果</CardTitle>
        <CardDescription>最终视频、剧本、分镜和质检结果。</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {isPending ? (
          <div className="flex items-center gap-3 rounded-md bg-muted px-4 py-3 text-sm text-muted-foreground">
            <Loader2 aria-hidden="true" className="animate-spin" />
            正在等待后端完成当前运行...
          </div>
        ) : null}

        {result ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <Metric label="Run ID" value={result.run_id ?? "本地运行"} />
              <Metric label="质检" value={`${Math.round((result.quality_report?.overall_score ?? 0) * 100)}%`} />
            </div>
            {result.final_video_url ? (
              <div className="rounded-md border bg-muted/40 p-4">
                <span className="text-xs font-medium text-muted-foreground">最终视频工件</span>
                <a className="mt-2 block break-all text-sm font-medium text-primary hover:underline" href={result.final_video_url} rel="noreferrer" target="_blank">
                  {result.final_video_url}
                </a>
              </div>
            ) : null}
            <div className="rounded-md border bg-muted/40 p-4">
              <span className="text-xs font-medium text-muted-foreground">质检说明</span>
              <p className="mt-2 text-sm leading-6">{result.quality_report?.details || "后端未返回质检说明。"}</p>
            </div>
            <SummaryList title="剧本" items={result.script ? [result.script] : []} />
            <SummaryList title="分镜" items={(result.storyboard ?? []).map((item) => `${item.scene_index}. ${item.description}`)} />
            <SummaryList title="视频片段" items={(result.video_segments ?? []).map((item) => `${item.scene_index}. ${item.video_url}`)} />
          </>
        ) : null}
      </CardContent>
    </Card>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border bg-muted/40 p-4">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      <p className="mt-2 break-all text-sm font-medium">{value}</p>
    </div>
  )
}

function SummaryList({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) {
    return null
  }
  return (
    <div className="rounded-md border bg-background p-4">
      <h3 className="text-sm font-semibold">{title}</h3>
      <div className="mt-3 grid gap-2">
        {items.map((item, index) => (
          <p key={`${title}-${index}`} className="break-words text-sm leading-6 text-muted-foreground">
            {item}
          </p>
        ))}
      </div>
    </div>
  )
}

function JsonPanel({ title, value }: { title: string; value: unknown }) {
  return (
    <div className="rounded-md border bg-background">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <FileJson aria-hidden="true" className="text-muted-foreground" />
        <h2 className="text-sm font-semibold">{title}</h2>
      </div>
      <pre className="max-h-[520px] overflow-auto p-4 text-xs leading-5 text-muted-foreground">
        {JSON.stringify(value, null, 2)}
      </pre>
    </div>
  )
}

function StatusMessage({ error, cancelStatus }: { error: Error | null; cancelStatus?: string }) {
  if (error) {
    return (
      <div className="rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm leading-6 text-destructive">
        {error.message}
      </div>
    )
  }
  if (cancelStatus) {
    return <div className="rounded-md border bg-muted/40 px-4 py-3 text-sm text-muted-foreground">取消结果：{cancelStatus}</div>
  }
  return null
}

function buildRunPayload({
  userRequest,
  productionPlan,
  commonRequirementsText,
  assetLibraryPath,
  uploadedAssets,
}: {
  userRequest: string
  productionPlan: ReturnType<typeof useWorkflowStore.getState>["productionPlan"]
  commonRequirementsText: string
  assetLibraryPath: string
  uploadedAssets: AssetItem[]
}): RunWorkflowRequest {
  const duration = Number.parseInt(productionPlan.duration_seconds, 10)
  return {
    user_request: userRequest,
    production_plan: {
      title: productionPlan.title,
      style: productionPlan.style,
      target_platform: productionPlan.target_platform,
      audience: productionPlan.audience,
      objective: productionPlan.objective,
      duration_seconds: Number.isFinite(duration) && duration > 0 ? duration : null,
      video_ratio: productionPlan.video_ratio,
      resolution: productionPlan.resolution,
      language: "zh-CN",
      requirements: splitLines(productionPlan.requirementsText),
      negative_prompts: splitLines(productionPlan.negativePromptsText),
      metadata: {},
    },
    common_video_requirements: splitLines(commonRequirementsText),
    asset_library_path: assetLibraryPath,
    uploaded_assets: uploadedAssets,
    human_feedback: [],
    target_scene_indexes: [],
  }
}

function buildFeedback(stage: StageName, instruction: string, sceneIndexesText: string, uploadedAssets: AssetItem[]): HumanFeedback[] {
  if (!instruction.trim()) {
    return []
  }
  return [
    {
      stage,
      instruction: instruction.trim(),
      scene_indexes: parseSceneIndexes(sceneIndexesText),
      attachments: uploadedAssets,
      metadata: {},
    },
  ]
}

function buildStageInput(
  stage: StageName,
  stageRequest: string,
  upstreamText: string,
  requestPayload: RunWorkflowRequest,
): Record<string, unknown> {
  const input: Record<string, unknown> = {}
  const request = stageRequest.trim()
  const script = upstreamText.trim()

  if (stage === "script_gen" && request) {
    input.user_request = request
  }

  if ((stage === "extract_elements" || stage === "storyboard") && script) {
    input.script = script
  }

  if (stage === "storyboard") {
    input.production_plan = requestPayload.production_plan
    input.common_video_requirements = requestPayload.common_video_requirements
  }

  return input
}

function buildStageModelConfigs(
  stage: StageName,
  values: {
    provider: string
    model: string
    temperature: string
    imageModel: string
    videoModel: string
  },
): Partial<Record<StageName, StageModelConfig>> {
  const temperature = Number.parseFloat(values.temperature)
  const config: StageModelConfig = {
    ...(values.provider ? { provider: values.provider as StageModelConfig["provider"] } : {}),
    ...(values.model.trim() ? { model: values.model.trim() } : {}),
    ...(Number.isFinite(temperature) ? { temperature } : {}),
    ...(values.imageModel.trim() ? { image_model: values.imageModel.trim() } : {}),
    ...(values.videoModel.trim() ? { video_model: values.videoModel.trim() } : {}),
    metadata: {},
  }

  const hasConfig = Object.keys(config).some((key) => key !== "metadata")
  return hasConfig ? { [stage]: config } : {}
}

function buildStatePatch(result: RunWorkflowResponse | null | undefined, scriptDraft: string): Record<string, unknown> {
  if (!result || scriptDraft === (result.script ?? "")) {
    return {}
  }
  return { script: scriptDraft }
}

function getNextStage(stage: StageName): StageName | null {
  const index = workflowStages.findIndex((item) => item.key === stage)
  return index >= 0 ? workflowStages[index + 1]?.key ?? null : null
}

function splitLines(value: string): string[] {
  return value
    .split(/\r?\n|,/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function parseSceneIndexes(value: string): number[] {
  return splitLines(value)
    .map((item) => Number.parseInt(item, 10))
    .filter((item) => Number.isFinite(item) && item > 0)
}

function createRunId(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `run-${Date.now()}`
}
