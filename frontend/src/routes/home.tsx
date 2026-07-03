import { useMemo } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import {
  Activity,
  ArrowRight,
  CheckCircle2,
  Clapperboard,
  Film,
  HeartPulse,
  Library,
  Loader2,
  Play,
  Sparkles,
} from "lucide-react"

import { getHealth, runWorkflow, type RunWorkflowResponse } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { useWorkflowStore } from "@/stores/workflow-store"

const workflowStages = [
  { key: "script_gen", label: "剧本" },
  { key: "extract_elements", label: "元素" },
  { key: "storyboard", label: "分镜" },
  { key: "generate_ref_images", label: "参考图" },
  { key: "retry_loop", label: "视频" },
  { key: "video_integration", label: "质检" },
  { key: "asset_management", label: "交付" },
]

const recentItems = [
  { name: "城市夜景宣传片", stage: "等待创建", detail: "准备接入 /run 工作流" },
  { name: "素材库管理", stage: "下一步", detail: "上传角色、场景、物体参考" },
  { name: "分镜编辑", stage: "规划中", detail: "后续支持阶段重跑和人工反馈" },
]

export function HomePage() {
  const draftRequest = useWorkflowStore((state) => state.draftRequest)
  const setDraftRequest = useWorkflowStore((state) => state.setDraftRequest)

  const healthQuery = useQuery({
    queryKey: ["backend-health"],
    queryFn: getHealth,
  })

  const runMutation = useMutation({
    mutationFn: runWorkflow,
  })

  const runResult = runMutation.data
  const completedCount = workflowStages.filter((stage) => runResult?.stage_status[stage.key]?.status === "success").length
  const progressValue = runMutation.isPending
    ? 50
    : runResult
      ? Math.round((completedCount / workflowStages.length) * 100)
      : 28

  const healthLabel = useMemo(() => {
    if (healthQuery.isLoading) {
      return "检查中"
    }

    if (healthQuery.data?.status === "ok") {
      return `已连接 · ${healthQuery.data.llm_provider}`
    }

    return "未连接"
  }, [healthQuery.data?.llm_provider, healthQuery.data?.status, healthQuery.isLoading])

  const healthVariant = healthQuery.data?.status === "ok" ? "secondary" : "outline"

  function handleRunWorkflow() {
    runMutation.mutate({ user_request: draftRequest })
  }

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b bg-background/95">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-5 sm:px-8">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-md bg-primary text-primary-foreground">
              <Film aria-hidden="true" />
            </div>
            <div className="flex flex-col">
              <span className="text-sm font-semibold leading-5">Video Agent Workflow</span>
              <span className="text-xs text-muted-foreground">多 Agent 视频生产控制台</span>
            </div>
          </div>

          <nav className="hidden items-center gap-6 text-sm text-muted-foreground md:flex">
            <a className="transition-colors hover:text-foreground" href="/">
              控制台
            </a>
            <a className="transition-colors hover:text-foreground" href="/legacy/preview.html">
              旧版预览
            </a>
            <a className="transition-colors hover:text-foreground" href="http://127.0.0.1:5000/health">
              后端健康
            </a>
          </nav>

          <Badge variant={healthVariant}>{healthLabel}</Badge>
        </div>
      </header>

      <main className="mx-auto flex max-w-7xl flex-col gap-8 px-5 py-10 sm:px-8 lg:py-14">
        <section className="grid gap-8 lg:grid-cols-[1.25fr_0.75fr] lg:items-start">
          <div className="flex min-h-[520px] flex-col justify-center gap-8">
            <div className="flex flex-col gap-5">
              <h1 className="max-w-3xl text-4xl font-semibold leading-tight tracking-normal text-foreground sm:text-5xl">
                用一个清晰的控制台，把视频生产流程跑起来。
              </h1>
              <p className="max-w-2xl text-base leading-8 text-muted-foreground">
                这里会承接 FastAPI + LangGraph 后端，管理剧本生成、元素提取、分镜、参考图、视频片段、质检重试和最终交付。
              </p>
            </div>

            <div className="flex flex-col gap-3 sm:flex-row">
              <Button size="lg" disabled={runMutation.isPending || !draftRequest.trim()} onClick={handleRunWorkflow}>
                {runMutation.isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}
                {runMutation.isPending ? "生成中" : "创建任务"}
              </Button>
              <Button size="lg" variant="outline" onClick={() => void healthQuery.refetch()}>
                <HeartPulse data-icon="inline-start" />
                查看健康状态
              </Button>
            </div>

            <div className="max-w-3xl rounded-lg border bg-muted/40 p-4">
              <label htmlFor="draft-request" className="text-sm font-medium">
                默认任务草稿
              </label>
              <textarea
                id="draft-request"
                className="mt-3 min-h-24 w-full resize-none rounded-md border bg-background px-3 py-3 text-sm leading-6 outline-none transition-colors placeholder:text-muted-foreground focus:border-primary focus:ring-2 focus:ring-ring/20"
                value={draftRequest}
                onChange={(event) => setDraftRequest(event.target.value)}
              />
            </div>
          </div>

          <Card className="lg:mt-6">
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Activity aria-hidden="true" />
                工作流预览
              </CardTitle>
              <CardDescription>先搭好前端底座，下一步接入真实运行结果。</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-6">
              <div className="flex items-center justify-between text-sm">
                <span className="font-medium">基础链路</span>
                <span className="text-muted-foreground">{completedCount || 2} / 7</span>
              </div>
              <Progress value={progressValue} />

              <div className="flex flex-col gap-3">
                {workflowStages.map((stage, index) => (
                  <div key={stage.key} className="flex items-center justify-between rounded-md border bg-background px-3 py-3">
                    <div className="flex items-center gap-3">
                      <span className="flex size-7 items-center justify-center rounded-md bg-accent text-xs font-semibold text-accent-foreground">
                        {index + 1}
                      </span>
                      <span className="text-sm font-medium">{stage.label}</span>
                    </div>
                    {runMutation.isPending ? (
                      <Loader2 aria-label="运行中" className="animate-spin text-primary" />
                    ) : runResult?.stage_status[stage.key]?.status === "success" || (!runResult && index < 2) ? (
                      <CheckCircle2 aria-label="已完成" className="text-primary" />
                    ) : (
                      <ArrowRight aria-label="待接入" className="text-muted-foreground" />
                    )}
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        </section>

        <RunResultPanel result={runResult} error={runMutation.error} isPending={runMutation.isPending} />

        <section className="grid gap-4 border-t pt-8 md:grid-cols-3">
          {recentItems.map((item) => (
            <article key={item.name} className="flex min-h-32 flex-col justify-between rounded-lg border bg-background p-5">
              <div className="flex items-start justify-between gap-4">
                <div className="flex flex-col gap-1">
                  <h2 className="text-sm font-semibold">{item.name}</h2>
                  <p className="text-sm leading-6 text-muted-foreground">{item.detail}</p>
                </div>
                {item.name === "素材库管理" ? (
                  <Library aria-hidden="true" className="text-muted-foreground" />
                ) : item.name === "分镜编辑" ? (
                  <Clapperboard aria-hidden="true" className="text-muted-foreground" />
                ) : (
                  <Sparkles aria-hidden="true" className="text-muted-foreground" />
                )}
              </div>
              <span className="text-xs font-medium text-primary">{item.stage}</span>
            </article>
          ))}
        </section>
      </main>
    </div>
  )
}

function RunResultPanel({
  result,
  error,
  isPending,
}: {
  result?: RunWorkflowResponse
  error: Error | null
  isPending: boolean
}) {
  if (!result && !error && !isPending) {
    return null
  }

  return (
    <section className="rounded-lg border bg-background p-5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-base font-semibold">运行结果</h2>
          <p className="text-sm leading-6 text-muted-foreground">这里展示 `/run` 返回的 mock 工作流结果。</p>
        </div>
        {result ? (
          <Badge variant={result.quality_report.is_passed ? "secondary" : "outline"}>
            质检 {Math.round(result.quality_report.overall_score * 100)}%
          </Badge>
        ) : null}
      </div>

      {isPending ? (
        <div className="mt-5 flex items-center gap-3 rounded-md bg-muted px-4 py-3 text-sm text-muted-foreground">
          <Loader2 aria-hidden="true" className="animate-spin" />
          正在等待后端生成剧本、分镜和视频工件...
        </div>
      ) : null}

      {error ? (
        <div className="mt-5 rounded-md border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm leading-6 text-destructive">
          后端暂时不可用：{error.message}
        </div>
      ) : null}

      {result ? (
        <div className="mt-5 grid gap-4 lg:grid-cols-[1fr_1.2fr]">
          <div className="rounded-md border bg-muted/40 p-4">
            <span className="text-xs font-medium text-muted-foreground">Run ID</span>
            <p className="mt-2 break-all text-sm font-medium">{result.run_id ?? "本地运行"}</p>
          </div>
          <div className="rounded-md border bg-muted/40 p-4">
            <span className="text-xs font-medium text-muted-foreground">最终视频工件</span>
            <a
              className="mt-2 block break-all text-sm font-medium text-primary hover:underline"
              href={result.final_video_url}
              rel="noreferrer"
              target="_blank"
            >
              {result.final_video_url}
            </a>
          </div>
          <div className="rounded-md border bg-muted/40 p-4 lg:col-span-2">
            <span className="text-xs font-medium text-muted-foreground">质检说明</span>
            <p className="mt-2 text-sm leading-6">{result.quality_report.details || "后端未返回质检说明。"}</p>
          </div>
        </div>
      ) : null}
    </section>
  )
}
