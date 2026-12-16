import { useEffect, useRef, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  ArrowUp,
  Bot,
  Check,
  ChevronRight,
  Images,
  Clapperboard,
  Clock3,
  Film,
  FolderPlus,
  History,
  Layers3,
  LoaderCircle,
  PanelLeft,
  PanelRight,
  Pause,
  Play,
  RefreshCw,
  Settings as SettingsIcon,
  Settings2,
  ShieldCheck,
  Sparkles,
  Workflow,
  X,
} from "lucide-react"
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { Canvas, ShotStrip } from "./Canvas"
import { Inspector } from "./Inspector"
import { Compare, ModelCalls, PreviewImpact, StepTrace } from "./Debug"
import type { Trace } from "./client"
import { ArtLibrary } from "./ArtLibrary"
import type { CardAction } from "./AssetList"
import { AssetCanvas, type CanvasRequest } from "./AssetCanvas"
import type { ArtworkPreview } from "./Artwork"
import { LocalEdit } from "./LocalEdit"
import { ModelSettings } from "./ModelSettings"
import { ExportControls, SavedFrameReview, VideoPreview, VideoSettings, money, videoSummary } from "./VideoControls"
import { BindingPlan, FramePlan } from "./FrameStrategy"
import { ProjectForm } from "./ProjectForm"
import { ShotMedia } from "./ShotMedia"
import { Storyboard } from "./Storyboard"
import {
  audioLabels,
  call,
  textOrigins,
  textSteps,
  upstream,
  type AssetRequirement,
  type Catalog,
  type Plan,
  type Preview,
  type Project,
  type Settings,
  type Version,
} from "./client"
import "./studio.css"

const changeLabels: Record<string, string> = {
  description: "画面",
  title: "标题",
  dialogue_or_voiceover: "旁白",
  caption: "字幕",
  duration: "时长",
  ai_visual_prompt: "提示词",
  shot_type: "景别",
  camera_movement: "运镜",
  sfx: "音效",
}
const modes = ["单步", "多选", "区间", "运行到此", "全流程"]
const seed = "做一个15秒的城市夜景宣传视频，设计3个镜头，只给第2镜做首尾帧，暂时不要生成视频"
const ideas = [
  ["规划分镜", "先设计3个分镜，先不出图"],
  ["试做参考帧", seed],
  ["自动制作", "自动完成整片"],
]
const defaultSettings: Settings = {
  user_request: "城市夜景宣传片",
  duration_seconds: 15,
  scene_count: 3,
  voiceover: true,
  ratio: "9:16",
  frame_mode: "auto",
}

// A non-secret setting version is enough to remember a project's opt-in in this tab.
const textChoice = (project: string) => "studio.text." + project
type Launch = { textRevision?: string; trialRevision?: string }

export default function Studio() {
  const cache = useQueryClient()
  const [id, setId] = useState(localStorage.getItem("studio.active") || "")
  const catalog = useQuery({ queryKey: ["studio"], queryFn: () => call<Catalog>(""), retry: 1 })
  const [error, setError] = useState("")
  const boot = useRef(false)
  const opening = useRef<{ id: string; preview: Preview } | undefined>(undefined)
  async function create(title: string, settings: Settings, options?: Launch) {
    const project = await call<Project>("/projects", { title, settings })
    cache.setQueryData(["studio-project", project.id], project)
    await catalog.refetch()
    if (options?.trialRevision) {
      const plan: Plan = {
        revision: project.revision,
        settings,
        nodes: upstream(catalog.data!.steps, "generate_ref_images"),
        scene_indexes: [1],
        pause_after: "",
        use_llm: false,
        real_images: true,
        ...(catalog.data?.supports_shot_design ? { single_image_test: true } : {}),
        reply: "单图测试 · " + settings.user_request + "。前六步使用本地模板，只向图片模型提交一张首帧。",
      }
      const preview = await call<Preview>("/projects/" + project.id + "/preview", plan, undefined, options.trialRevision)
      if (preview.images !== 1 || preview.videos || preview.plan.use_llm || preview.plan.real_video) {
        throw new Error("单图计划范围不正确，已停止。")
      }
      opening.current = { id: project.id, preview }
    } else if (options?.textRevision) {
      sessionStorage.setItem(textChoice(project.id), options.textRevision)
    }
    setId(project.id)
  }
  useEffect(() => {
    if (!catalog.data) return
    const list = catalog.data.projects
    if (!list.length && !boot.current) {
      boot.current = true
      create(defaultSettings.user_request, { ...defaultSettings,
        frame_mode: catalog.data.supports_shot_design ? "auto" : "first_frame_only" }).catch((e) => setError(e.message))
    } else if (list.length && !list.some((item) => item.id === id)) setId(list[0].id)
  }, [catalog.data, id])
  const query = useQuery({
    queryKey: ["studio-project", id],
    enabled: !!id && !!catalog.data?.projects.some((p) => p.id === id),
    queryFn: () => call<Project>("/projects/" + id),
    retry: 1,
    refetchInterval: (q) => q.state.data?.run?.status === "running" ? 400 :
      q.state.data?.artwork?.status === "running" ? 1000 : false,
  })
  useEffect(() => {
    if (id) localStorage.setItem("studio.active", id)
    if (opening.current?.id === id) opening.current = undefined
  }, [id])
  // Renames from a new brief or a restored version also arrive through project polling.
  const title = query.data?.title
  const listedTitle = catalog.data?.projects.find((item) => item.id === id)?.title
  useEffect(() => {
    if (!title || !listedTitle || title === listedTitle) return
    cache.setQueryData<Catalog>(["studio"], (current) => current && ({
      ...current,
      projects: current.projects.map((item) => item.id === id ? { ...item, title } : item),
    }))
  }, [cache, id, listedTitle, title])
  const problem = error || catalog.error?.message || query.error?.message
  if (!catalog.data || !query.data)
    return (
      <main className="vs-loading">
        <Clapperboard size={28} />
        <strong>映作 · 视频工作台</strong>
        {problem ? (
          <>
            <span>{problem}</span>
            <button onClick={() => location.reload()}>重新连接</button>
          </>
        ) : (
          <LoaderCircle className="animate-spin" />
        )}
      </main>
    )
  return (
    <Workspace
      key={id}
      project={query.data}
      catalog={catalog.data}
      initialPreview={opening.current?.id === id ? opening.current.preview : undefined}
      onProject={setId}
      create={create}
      update={(p) => cache.setQueryData(["studio-project", id], p)}
      refresh={() => query.refetch()}
    />
  )
}

type Props = {
  project: Project
  catalog: Catalog
  onProject: (id: string) => void
  create: (title: string, settings: Settings, options?: Launch) => Promise<void>
  initialPreview?: Preview
  update: (p: Project) => void
  refresh: () => void
}

function Workspace({ project: p, catalog, onProject, update, refresh, create, initialPreview }: Props) {
  const cache = useQueryClient()
  const sound = p.settings.audio_mode ?? (p.settings.voiceover ? "narration" : "source")
  const steps = catalog.steps.map((item) => item.id === "video_generation" && catalog.video ? {
    ...item, summary: videoSummary(catalog.video, p.settings),
  } : item.id !== "voiceover" ? item : {
    ...item, label: audioLabels[sound],
    description: sound === "narration" ? "按镜头安排旁白，可选择使用本机语音包配音。" :
      sound === "music" ? "跳过旁白。在镜头素材中导入全片配乐，导出时替换原声。" :
      sound === "silent" ? "跳过旁白，导出时移除全部声音。" : "跳过旁白，保留已有视频片段的原声。",
  })
  const path = "/projects/" + p.id
  const [mode, setMode] = useState("单步")
  const [focus, setFocus] = useState("brief")
  const [selected, setSelected] = useState(["brief"])
  const [scenes, setScenes] = useState<number[]>([])
  const [start, setStart] = useState("")
  const [draft, setDraft] = useState("")
  const [choice, remember] = useState(() => sessionStorage.getItem(textChoice(p.id)))
  const useLLM = catalog.llm_enabled && !!choice && choice === catalog.models_revision
  function setLLM(enabled: boolean, revision: string) {
    if (enabled) sessionStorage.setItem(textChoice(p.id), revision)
    else sessionStorage.removeItem(textChoice(p.id))
    remember(enabled ? revision : null)
    setAuto(false)
  }
  const [trace, setTrace] = useState<Trace>()
  const [compare, setCompare] = useState<Project>()
  const [auto, setAuto] = useState(false)
  const [dialog, setDialog] = useState(initialPreview ? "执行预览" : "")
  const [initialAsset, setInitialAsset] = useState<AssetRequirement>()
  const [cardAction, setCardAction] = useState<CardAction>()
  const [initialDesign, setInitialDesign] = useState<ArtworkPreview>()
  const [placed, setPlaced] = useState<string>()
  const [canvasRequest, setCanvasRequest] = useState<CanvasRequest>()
  function openLibrary(item?: AssetRequirement, action?: CardAction, design?: ArtworkPreview) {
    setInitialAsset(item)
    setCardAction(action)
    setInitialDesign(design)
    setDialog("素材库")
  }
  function openCanvas(id?: string, request?: CanvasRequest) {
    setCanvasRequest(request)
    setPlaced(id)
    setDialog("素材画布")
  }
  const [preview, setPreview] = useState<Preview | undefined>(initialPreview)
  const [pendingPlan, setPendingPlan] = useState<Plan>()
  const adjustingLimit = (dialog === "调整生图上限" || dialog === "调整视频上限") && !!preview
  const replacedFrames = preview?.scopes.generate_ref_images || []
  const existingImages = p.outputs.generate_ref_images?.filter(
    (row) => replacedFrames.includes(row.scene_index) && !preview?.frame_plan?.[row.scene_index]?.reuse_first_url &&
      row.first_frame_url?.startsWith("studio-reference://")
  ).map((row) => row.scene_index)
  const [versions, setVersions] = useState<Version[]>([])
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const [left, toggleLeft] = useState(true)
  const [right, toggleRight] = useState(true)
  const chatEnd = useRef<HTMLDivElement>(null)
  const busy = p.run?.status === "running"
  const makingArtwork = p.artwork?.status === "running"
  const disabled = busy || pending || makingArtwork
  const step = steps.find((s) => s.id === focus) || steps[0]
  const label = (key: string) => {
    if (key === "voiceover" && dialog === "执行预览" && preview?.plan.settings.audio_mode) {
      return audioLabels[preview.plan.settings.audio_mode]
    }
    return steps.find((s) => s.id === key)?.label || key
  }
  const done = Object.values(p.status).filter((v) => v === "success").length
  const origins = textOrigins(p)
  const hasDrafts = textSteps.some((id) => p.status[id] === "success" && origins[id] === "local")
  const lastLocal = p.run?.id && !p.run.plan.use_llm &&
    p.logs.some((log) => log.run_id === p.run?.id && log.status === "success" && origins[log.node] === "local")
  const textHint = useLLM ? undefined : catalog.llm_enabled
    ? "在「参数」勾选使用真实文本模型并保存，即可重做。"
    : catalog.can_configure ? "可在「设置」配置并启用真实文本模型。" : "请先在服务端启用文本模型。"
  const previewText = preview && textSteps.some((key) => preview.scopes[key]?.length)
  const videoOnly = preview?.plan.nodes.length === 1 && preview.plan.nodes[0] === "video_generation"
  const videoOptions = preview?.plan.nodes.includes("video_generation") && catalog.video && preview.video_plan &&
    <VideoPreview catalog={catalog.video} preview={preview} project={p} busy={disabled} inspect={inspect} pendingPlan={pendingPlan}
      limit={catalog.media.videos} settings={catalog.can_configure ? () => setDialog("调整视频上限") : undefined} />
  // A reused downstream result can omit its inputs from both scopes and reused.
  // Switching the project to a model does not replace those earlier drafts.
  const keptDrafts = preview ? textSteps.filter((id) =>
    origins[id] === "local" && p.status[id] === "success" && !preview.scopes[id]?.length &&
    (preview.plan.nodes.includes(id) || Object.keys(preview.scopes).some((key) =>
      preview.scopes[key]?.length && upstream(steps, key).includes(id)))
  ) : []
  const shotList = p.status.storyboard === "success" ? p.outputs.storyboard || [] : []
  useEffect(() => {
    chatEnd.current?.scrollIntoView({ block: "nearest" })
  }, [p.history.length, p.run?.status, p.artwork?.status])

  async function perform(action: () => Promise<void>) {
    setError("")
    setPending(true)
    try {
      await action()
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败")
      void cache.invalidateQueries({ queryKey: ["studio"], exact: true })
      refresh()
    } finally {
      setPending(false)
    }
  }
  function pick(id: string, multi = false, via = mode) {
    setFocus(id)
    if (multi || via === "多选") {
      setMode("多选")
      setSelected((prev) => (prev.includes(id) ? prev.filter((key) => key !== id) : [...prev, id]))
    } else if (via === "区间") {
      if (!start) {
        setStart(id)
        setSelected([id])
      } else {
        const first = steps.findIndex((s) => s.id === start)
        const last = steps.findIndex((s) => s.id === id)
        setSelected(steps.slice(Math.min(first, last), Math.max(first, last) + 1).map((s) => s.id))
        setStart("")
      }
    } else if (via === "运行到此") setSelected(upstream(steps, id))
    else if (via === "全流程") {
      setSelected(steps.map((s) => s.id))
      setScenes([])
    } else setSelected([id])
  }
  function chooseMode(next: string) {
    setMode(next)
    setStart("")
    if (next === "多选" || next === "区间") setSelected([])
    else pick(focus, false, next)
  }
  function makePlan(nodes: string[]): Plan {
    return {
      revision: p.revision,
      nodes,
      settings: p.settings,
      scene_indexes: scenes,
      pause_after: "",
      use_llm: useLLM,
      reuse_valid: nodes.length === steps.length,
    }
  }
  async function run(plan: Plan, confirmation?: string, revision = catalog.models_revision) {
    const result = await call<Project>(path + "/run", plan, confirmation, revision)
    update(result)
    setDialog("")
    setDraft("")
    setScenes(plan.scene_indexes)
    setFocus(plan.nodes.at(-1) || "storyboard")
    setSelected(plan.nodes.length ? plan.nodes : ["storyboard"])
    setMode(plan.nodes.length <= 1 ? "单步" : plan.nodes.length === steps.length ? "全流程" : "多选")
  }
  async function fetchPreview(plan: Plan, revision = catalog.models_revision) {
      const result = await call<Preview>(path + "/preview", plan, undefined, revision)
      const onlyWriting = plan.nodes.length && plan.nodes.every((id) => textSteps.includes(id) || id === "asset_binding")
      if (onlyWriting && (result.images || result.videos || result.real_media || result.plan.real_images ||
        result.plan.real_video || result.plan.use_llm !== plan.use_llm ||
        [...result.plan.nodes, ...Object.keys(result.scopes)].some((id) => !plan.nodes.includes(id)))) {
        throw new Error("预览超出了所选步骤，已停止。请重新检查运行范围。")
      }
      setPreview({
        ...result,
        models_revision: result.models_revision || revision,
        planning_calls: dialog === "执行预览" || adjustingLimit ? preview?.planning_calls : undefined,
      })
      setDialog("执行预览")
  }
  function inspect(plan: Plan, revision = catalog.models_revision) {
    // Reflect toggles immediately, but never submit the old quote if repricing fails.
    setPendingPlan(plan)
    if (preview?.confirmation) setPreview({ ...preview, confirmation: "" })
    void perform(() => fetchPreview(plan, revision)).finally(() => setPendingPlan(undefined))
  }
  function previewPreparation() {
    // Keep this shortcut separate from chat automation, even if auto-execute is checked.
    const nodes = [...textSteps, "asset_binding"]
    inspect({
      ...makePlan(nodes),
      scene_indexes: [],
      reuse_valid: false,
      real_images: false,
      real_video: false,
      reply: "从主题策划到素材绑定，覆盖全片。不会生成图片或视频，旧版本可从历史恢复。",
    })
  }
  function ask(text: string) {
    if (!text.trim() || disabled) return
    perform(async () => {
      const data = await call<Preview | {
        project: Project; canvas?: CanvasRequest; collect?: boolean; design?: ArtworkPreview
      }>(path + "/chat", {
        revision: p.revision,
        message: text,
        use_llm: useLLM,
        selected_nodes: selected,
        selected_shots: scenes,
      }, undefined, catalog.models_revision)
      if ("project" in data) {
        update(data.project)
        setDraft("")
        if (data.canvas) openCanvas(undefined, data.canvas)
        if (data.design) openLibrary(undefined, undefined, data.design)
        if (data.collect && data.project.assets.length > p.assets.length) {
          const first = data.project.assets[p.assets.length]
          openLibrary(data.project.asset_plan?.find((item) => item.card_ids.includes(first.id)))
        }
        return
      }
      if (
        auto &&
        !data.real_media &&
        !data.plan.video_choice && !Object.keys(data.plan.video_choices || {}).length &&
        data.plan.video_budget_fen == null &&
        !data.errors.length &&
        (!data.plan.export_mode || data.plan.export_mode === "mock") &&
        (Object.keys(data.scopes).length || data.plan.changes?.length)
      )
        await run(data.plan, undefined, data.models_revision)
      else {
        setPreview({ ...data, models_revision: data.models_revision || catalog.models_revision })
        setDialog("执行预览")
      }
    })
  }
  const issues = error && (
    <div className="vs-error" role="alert">
      {error}
      <button aria-label="关闭错误" onClick={() => setError("")}>
        <X size={14} />
      </button>
    </div>
  )
  function service(action: string) {
    perform(async () => {
      if (action === "resume" && (p.run?.edited || p.run?.plan.use_llm || p.run?.plan.real_images || p.run?.plan.real_video)) {
        const result = await call<Preview>(path + "/resume-preview", { revision: p.revision }, undefined, catalog.models_revision)
        setPreview({ ...result, models_revision: result.models_revision || catalog.models_revision })
        setDialog("执行预览")
        return
      }
      const result = await call<Project>(path + "/" + action, { revision: p.revision }, undefined, catalog.models_revision)
      if (action === "pause") refresh()
      else {
        update(result)
        setDialog("")
        setScenes([])
        chooseMode("单步")
      }
    })
  }
  return (
    <main className="video-studio">
      <header className="vs-top">
        <div className="vs-brand">
          <span>
            <Clapperboard size={20} />
          </span>
          映作
        </div>
        <div className="vs-project">
          <select aria-label="切换项目" value={p.id} onChange={(e) => onProject(e.target.value)}>
            {catalog.projects.map((x) => (
              <option key={x.id} value={x.id}>
                {x.title}
              </option>
            ))}
          </select>
          <button
            title="新建项目"
            onClick={() => setDialog("新建项目")}
          >
            <FolderPlus />
          </button>
        </div>
        <div className="vs-spacer" />
        <span className="vs-safe">
          <ShieldCheck size={15} />
          {makingArtwork || (busy && (p.run?.plan.real_images || p.run?.plan.real_video))
            ? "真实生成中"
            : catalog.media?.images || catalog.media?.videos
              ? "默认模拟"
              : "媒体模拟"}
        </span>
        <button
          onClick={() => setDialog("项目参数")}
          title="项目参数"
        >
          <Settings2 />
          <span>参数</span>
        </button>
        <button
          onClick={() =>
            perform(async () => {
              setVersions(await call<Version[]>(path + "/versions"))
              setDialog("版本历史")
            })
          }
          title="版本历史"
        >
          <History />
          <span>历史</span>
        </button>
        <button title="素材库" onClick={() => openLibrary()}>
          <Images />
          <span>素材库</span>
        </button>
        <button title="本地剪辑" onClick={() => setDialog("本地剪辑")}>
          <Film />
          <span>本地剪辑</span>
        </button>
        <button title="模型与密钥" aria-label="设置" onClick={() => setDialog("模型与密钥")}>
          <SettingsIcon />
          <span>设置</span>
        </button>
        {busy ? (
          <button className="vs-primary" onClick={() => service("pause")}>
            <Pause />
            暂停
          </button>
        ) : (
          <button
            className="vs-primary"
            disabled={disabled || !selected.length || !!start}
            onClick={() => inspect(makePlan(selected))}
          >
            <Play size={14} fill="currentColor" />
            运行{selected.length > 1 ? " " + selected.length + " 步" : "所选"}
          </button>
        )}
      </header>
      {!dialog && issues}
      <div className="vs-body" data-left={left} data-right={right}>
        {left && (
          <aside className="vs-assistant">
            <div className="vs-pane-title">
              <span className="vs-mark">
                <Bot size={20} />
              </span>
              <b>导演 Agent</b>
              <span className="vs-spacer" />
              <button
                className="vs-tag"
                title={useLLM ? (catalog.text_model || "真实文本模型") + " · 可能计费" : "配置模型与密钥"}
                onClick={() => setDialog("模型与密钥")}
              >{useLLM ? "文本模型" : "本地规划"}</button>
            </div>
            <div className="vs-chat">
              <div className="vs-salute">
                <Sparkles size={19} />
                <strong>想拍一支什么样的视频？</strong>
                <p>说说想拍的内容，或指定要调整的镜头。我会把计划同步到画布。</p>
              </div>
              <div className="vs-ideas">
                {ideas.map(([name, msg]) => (
                  <button disabled={disabled} key={name} onClick={() => setDraft(msg)} title={msg}>
                    {name}
                    <ChevronRight size={14} />
                  </button>
                ))}
              </div>
              <details className="vs-memory">
                <summary>项目记忆 · {p.memory?.length || 0}</summary>
                {p.memory?.map((item, i) => (
                  <div key={item}>
                    <span>{item}</span>
                    <button
                      title="移除此条记忆"
                      aria-label={"移除第" + (i + 1) + "条记忆"}
                      disabled={disabled}
                      onClick={() => ask("删除第" + (i + 1) + "条记忆")}
                    >
                      <X size={14} />
                    </button>
                  </div>
                ))}
                <button disabled={disabled} onClick={() => setDraft("记住：")}>
                  ＋ 记下创作要求
                </button>
              </details>
              {p.history.map((line, i) => (
                <div className={"vs-line vs-chat-" + line.role} key={i}>
                  {line.content}
                  <ModelCalls calls={line.calls} label="导演" />
                </div>
              ))}
              {p.run && (
                <div className="vs-last" data-status={p.run.status} data-local={!!lastLocal}>
                  <strong>
                    {busy
                      ? "执行中"
                      : p.run.status === "failed"
                        ? "需要处理"
                        : p.run.status === "paused"
                          ? "已暂停"
                          : lastLocal ? "本地样稿 · 未调用文本模型" : "本次执行"}
                  </strong>
                  <p>
                    {busy
                      ? p.run.active
                          .map((id) => {
                            const todo = p.run?.remaining?.[id]
                            return (
                              label(id) + (todo?.length && todo[0] !== 0 ? "（剩 " + todo.length + " 镜）" : "")
                            )
                          })
                          .join(" · ") || "调度中…"
                      : p.run.detail}
                  </p>
                  {!busy && p.review && <p>{p.review.advice}</p>}
                  {!busy && !!p.review?.total_warnings && (
                    <details>
                      <summary>发现 {p.review.total_warnings} 条制作建议</summary>
                      {p.review.warnings.map((line) => (
                        <p key={line}>{line}</p>
                      ))}
                    </details>
                  )}
                  {["paused", "failed"].includes(p.run.status) && (
                    <button disabled={disabled} onClick={() => service("resume")}>
                      <RefreshCw />
                      继续剩余步骤
                    </button>
                  )}
                </div>
              )}
              {p.artwork && (p.artwork.status !== "success" || p.artwork.kind === "clip") && (
                <div className="vs-last" data-status={p.artwork.status}>
                  <strong>素材库 · {p.artwork.name}</strong>
                  <p>{p.artwork.detail}</p>
                  {p.artwork.kind === "clip" && <button onClick={() => openCanvas()}>查看素材画布</button>}
                </div>
              )}
              <div ref={chatEnd} />
            </div>
            <div className="vs-input">
              {useLLM ? (
                <div className="ms-active">
                  <span title={catalog.text_model}>可能计费 · {catalog.text_model || "真实文本模型"}</span>
                  <button disabled={disabled} onClick={() => setLLM(false, catalog.models_revision)}>切回本地</button>
                </div>
              ) : (
                <div className="vs-local-mode">
                  <span>本地样稿 · 不调用文本模型</span>
                  {catalog.llm_enabled || catalog.can_configure ? (
                    <button type="button" disabled={disabled} title={textHint}
                      onClick={() => setDialog(catalog.llm_enabled ? "项目参数" : "模型与密钥")}>
                      {catalog.llm_enabled ? "启用真实文本" : "配置文本模型"}
                    </button>
                  ) : <span>{textHint}</span>}
                </div>
              )}
              <button type="button" className="vs-prepare" disabled={disabled} onClick={previewPreparation}
                title="全片从主题策划到素材绑定，仅预览，不生成图片或视频">
                <RefreshCw size={13} />
                {textSteps.some((id) => p.outputs[id] != null) ? "预览重做前 6 步" : "预览前 6 步"}
                <span>至素材绑定</span>
              </button>
              <div className="vs-prompt">
                <textarea
                  rows={3}
                  value={draft}
                  placeholder={
                    scenes.length ? "例如，调整选中镜头的运镜" : "给导演发送指令，或说「重跑选中步骤」"
                  }
                  aria-label="给导演发送指令"
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault()
                      ask(draft)
                    }
                  }}
                />
                <div>
                  <label title="自动执行通过校验的导演计划">
                    <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
                    自动执行
                  </label>
                  <button
                    className="vs-primary"
                    aria-label="发送"
                    disabled={disabled || !draft.trim()}
                    onClick={() => ask(draft)}
                  >
                    {pending ? <LoaderCircle className="animate-spin" /> : <ArrowUp />}
                  </button>
                </div>
              </div>
              <div className="vs-links">
                <span>版本 {p.revision}</span>
              </div>
            </div>
          </aside>
        )}
        <section className="vs-stage">
          <div className="vs-tools">
            <button
              aria-label="切换导演面板"
              title="切换导演面板"
              aria-pressed={left}
              onClick={() => toggleLeft(!left)}
            >
              <PanelLeft />
            </button>
            <div className="vs-modes">
              {modes.map((item) => (
                <button aria-pressed={mode === item} key={item} onClick={() => chooseMode(item)}>
                  {item}
                </button>
              ))}
            </div>
            <button
              aria-label="切换节点检查器"
              title="切换节点检查器"
              aria-pressed={right}
              onClick={() => toggleRight(!right)}
            >
              <PanelRight />
            </button>
          </div>
          <div className="vs-caption">
            <Workflow size={15} />
            <b>制作流程</b>
            <button className="vs-timeline" onClick={() => openCanvas()}>
              <Workflow size={14} />素材画布
            </button>
            <span>
              {done} / {steps.length} 完成{hasDrafts && "（含样稿）"}
            </span>
            <div className="vs-spacer" />
            {mode === "区间" ? (
              <span>{start ? "请选择结束步骤" : "选择起点和终点"}</span>
            ) : (
              <span>
                {p.settings.ratio}　{p.settings.duration_seconds} 秒　{p.settings.scene_count} 镜
              </span>
            )}
            {!!shotList.length && (
              <button className="vs-timeline" onClick={() => setDialog("镜头素材")}>
                <Images size={14} />
                镜头素材
              </button>
            )}
            {!!shotList.length && (
              <button className="vs-timeline" onClick={() => setDialog("分镜与时间线")}>
                <Layers3 size={14} />
                分镜与时间线
              </button>
            )}
          </div>
          <Canvas
            projectId={p.id}
            definition={steps}
            selected={selected}
            focus={focus}
            status={p.status}
            origins={origins}
            onPick={pick}
            onSelect={(ids) => {
              setMode("多选")
              setStart("")
              setSelected(ids)
              if (ids.length) setFocus(ids[0])
            }}
          />
          <ShotStrip
            scenes={shotList}
            designs={p.shot_design}
            selected={scenes}
            onChange={(ids) => {
              setScenes(ids)
              if (ids.length && mode === "全流程") setMode("多选")
            }}
          />
        </section>
        {right && (
          <div className="vs-side">
            <Inspector
              key={p.id}
              project={p}
              onLibrary={openLibrary}
              step={step}
              definition={steps}
              origins={origins}
              textHint={textHint}
              disabled={disabled}
              onEdit={async (key, value) => {
                const result = await call<Project>(path + "/edit/" + key, { revision: p.revision, value })
                update(result)
              }}
              onTrace={(revision) =>
                perform(async () => {
                  setTrace(await call<Trace>(path + "/trace/" + revision))
                  setDialog("步骤调试")
                })
              }
              onRun={(id) => inspect(makePlan([id]))}
              onVideo={catalog.video ? () => setDialog("视频规格") : undefined}
              onTakes={() => setDialog("镜头素材")}
            />
          </div>
        )}
      </div>
      <Dialog
        open={!!dialog}
        onOpenChange={(open) => {
          if (!open) {
            setCardAction(undefined)
            setDialog(adjustingLimit ? "执行预览" : "")
            setError("")
          }
        }}
      >
        <DialogContent
          className="vs-modal sm:max-w-[610px]"
          style={
            dialog === "素材画布" ? { width: "min(96vw, 1240px)", maxWidth: "1240px" } :
            ["分镜与时间线", "素材库", "镜头素材", "版本对比", "步骤调试"].includes(dialog)
              ? { width: "min(94vw,920px)", maxWidth: "920px" }
              : undefined
          }
        >
          <DialogTitle>{dialog}</DialogTitle>
          <DialogDescription className="sr-only">视频项目的{dialog}</DialogDescription>
          {issues}
          {(dialog === "模型与密钥" || adjustingLimit) && (
            <ModelSettings
              canConfigure={catalog.can_configure}
              fromPreview={adjustingLimit}
              videoPreview={dialog === "调整视频上限"}
              suggestedVideos={preview?.videos}
              suggestedImages={adjustingLimit ? preview.images :
                shotList.length ? (p.shot_design || []).reduce((n, shot) => n + shot.count, 0) : 0}
              disabled={disabled}
              onClose={() => setDialog(adjustingLimit ? "执行预览" : "")}
              onSaved={async (prefs, revision, textChanged) => {
                await cache.invalidateQueries({ queryKey: ["studio"], exact: true })
                // A quota change alone must not turn real text back on for this project.
                setLLM(prefs.text_enabled && (textChanged || useLLM), revision)
                if (adjustingLimit) {
                  setDialog("执行预览")
                  await fetchPreview({
                    ...preview.plan,
                    use_llm: preview.plan.use_llm && prefs.text_enabled,
                    real_images: !!preview.plan.real_images && prefs.image_limit > 0,
                    real_video: !!preview.plan.real_video && prefs.video_limit > 0,
                  }, revision)
                  return
                }
                setPreview(undefined)
              }}
              onImageTrial={(theme, revision) => create(
                "单图测试 · " + theme.slice(0, 24),
                { ...defaultSettings, scene_count: 1, duration_seconds: 5, user_request: theme,
                  frame_mode: "first_frame_only", voiceover: false },
                { trialRevision: revision }
              )}
            />
          )}
          {dialog === "步骤调试" && trace && (
            <StepTrace
              data={trace}
              label={label}
              disabled={disabled}
              retry={() =>
                inspect({
                  ...makePlan([trace.entry.node]),
                  source_assets: trace.source_assets,
                  instruction: trace.instruction,
                  scene_indexes: trace.entry.scope?.filter((n) => n !== 0) || [],
                })
              }
            />
          )}
          {dialog === "版本对比" && compare && (
            <Compare source={compare} project={p} label={label} back={() => setDialog("版本历史")} />
          )}
          {dialog === "镜头素材" && (
            <ShotMedia
              project={p}
              video={catalog.video}
              onVideo={(id) => { setScenes([id]); setDialog("视频规格") }}
              disabled={disabled}
              initialShot={scenes[0]}
              update={update}
              previewFrames={(ids) => inspect({
                ...makePlan(["asset_binding", "generate_ref_images"]),
                scene_indexes: ids, reuse_valid: true, use_llm: false, real_images: false, real_video: false,
              })}
              exportPlan={(export_mode) =>
                inspect({
                  ...makePlan([
                    "quality_check",
                    "voiceover",
                    "subtitles",
                    "timeline",
                    "video_integration",
                    "asset_management",
                  ]),
                  export_mode,
                  reuse_valid: true,
                  scene_indexes: [],
                })
              }
            />
          )}
          {dialog === "视频规格" && catalog.video && <VideoSettings project={p} catalog={catalog.video}
            initial={scenes} busy={disabled} onSave={(settings, ids) => perform(async () => {
              const next = settings === p.settings ? p : await call<Project>(path + "/settings", { revision: p.revision, settings })
              if (next !== p) update(next)
              if (ids?.length) {
                await fetchPreview({ ...makePlan(["video_generation"]), revision: next.revision,
                  settings: next.settings, scene_indexes: ids, use_llm: false, real_video: false, reuse_valid: true })
              } else setDialog("")
            })} />}
          {dialog === "素材库" && <ArtLibrary project={p} modelsRevision={catalog.models_revision}
            disabled={disabled} onUpdate={update} projects={catalog.projects} initial={initialAsset} action={cardAction} design={initialDesign} onCanvas={openCanvas}
            rebind={(ids) => inspect({ ...makePlan(["asset_binding"]), scene_indexes: ids, use_llm: false })} />}
          {dialog === "素材画布" && <AssetCanvas project={p} modelsRevision={catalog.models_revision} video={catalog.video}
            disabled={disabled} add={placed} request={canvasRequest} useLLM={useLLM} update={update} library={() => openLibrary()}
            write={(ids, instruction) => inspect({
              ...makePlan(upstream(steps, "story_gen")), source_assets: ids, instruction, scene_indexes: [],
              reply: "从连入的素材创作，重写主题策划、大纲和剧本。不会自动生成图片或视频。",
            })} />}
          {dialog === "分镜与时间线" && (
            <Storyboard
              project={p}
              disabled={disabled}
              initialShot={scenes[0]}
              onSpeak={(i) => inspect({ ...makePlan(["voiceover"]), scene_indexes: [i], local_speech: true })}
              onVideo={catalog.video ? (i) => { setScenes([i]); setDialog("视频规格") } : undefined}
              onEdit={async (value, frame_mode, frame_overrides) => {
                const next = await call<Project>(path + "/edit/storyboard", {
                  revision: p.revision, value, frame_mode, frame_overrides,
                })
                update(next)
                return next
              }}
            />
          )}
          {dialog === "本地剪辑" && (
            <LocalEdit
              subtitles={
                p.status.subtitles === "success"
                  ? (p.outputs.subtitles || []).filter((cue) => cue.text.trim())
                  : []
              }
            />
          )}
          {dialog === "执行预览" && preview && (
            <>
              {preview.plan.reply && <p className="vs-reply">{preview.plan.reply}</p>}
              {!!preview.plan.source_assets?.length && <div className="vs-text-plan">
                <strong>画布创作 · {preview.plan.source_assets.length} 项素材</strong>
                <p>{preview.plan.source_assets.map((id) => {
                  const card = p.assets.find((c) => c.id === id)
                  return card ? card.name + (card.look ? " · " + card.look : "") + " v" + card.version : "素材已失效"
                }).join("、")}</p>
                <p>{preview.plan.instruction}</p>
                <button className="vs-secondary" onClick={() => openCanvas()}>返回素材画布</button>
              </div>}
              {previewText && (
                <div className="vs-text-plan" data-local={!preview.plan.use_llm}>
                  {preview.plan.use_llm ? (
                    <strong>使用真实文本模型 · 可能计费</strong>
                  ) : (
                    <>
                      <strong>本地样稿 · 本次执行不调用文本模型</strong>
                      <p>文字内容由本地模板生成，供检查结构与流程。{textHint}</p>
                    </>
                  )}
                  {!preview.plan.source_assets?.length && <details>
                    <summary>查看创作要求</summary>
                    <p>{preview.plan.settings.user_request}</p>
                    {preview.plan.settings.requirements && <p>{preview.plan.settings.requirements}</p>}
                  </details>}
                </div>
              )}
              {!!keptDrafts.length && (videoOnly ?
                <small className="ms-caution">沿用本地样稿。本次不重写分镜。</small> :
                <div className="vs-text-plan" data-local="true">
                  <strong>本次不会重写以下本地样稿</strong>
                  <p>{keptDrafts.map(label).join("、")}</p>
                  <p>{textHint}如需重新创作，请在导演面板点「预览重做前 6 步」。</p>
                </div>
              )}
              <ModelCalls calls={preview.planning_calls} label="导演已规划" />
              {preview.models_revision && preview.models_revision !== catalog.models_revision && (
                <p className="vs-error" role="alert">模型设置已变更，请关闭此窗口，核对当前模型后重新预览。</p>
              )}
              {!!preview.max_text_requests && (
                <p className="ms-caution">继续执行将向文本模型发送相关项目文字，含校验和修正最多 {preview.max_text_requests} 次请求，可能计费。</p>
              )}
              {preview.plan.changes?.map((c) => {
                const old = shotList.find((s) => s.scene_index === c.scene_index) as
                  Record<string, unknown> | undefined
                return (
                  <div className="vs-change" key={c.scene_index + c.field}>
                    <b>
                      第 {c.scene_index} 镜 · {changeLabels[c.field] || c.field}
                    </b>
                    <del>{String(old?.[c.field] || "原内容为空")}</del>
                    <ins>{c.value || "清空"}</ins>
                  </div>
                )
              })}
              <div className="vs-summary">
                <Layers3 />
                {Object.keys(preview.scopes).length} 个步骤
                <span />
                {preview.plan.real_images ? "真实" : "模拟"} {preview.images} 张图 ·{" "}
                {preview.plan.real_video ? "真实" : "模拟"} {preview.videos} 段视频
              </div>
              {videoOnly && <SavedFrameReview key={p.revision} project={p} preview={preview} disabled={disabled}
                review={(ids) => perform(async () => {
                  const next = await call<Project>(path + "/frames/review", { revision: p.revision, scene_indexes: ids })
                  update(next)
                  const choices = Object.entries(preview.plan.video_choices || {}).filter(([i]) => ids.includes(+i))
                  await fetchPreview({ ...preview.plan, revision: next.revision, settings: next.settings, scene_indexes: ids,
                    video_choices: Object.fromEntries(choices), use_llm: false, real_video: false, real_images: false,
                    reply: "已沿用第 " + ids.join("、") + " 镜参考图。本次只预览所选镜头，未调用模型。" })
                })} />}
              {videoOnly && videoOptions}
              <BindingPlan preview={preview} projectId={p.id} />
              {!preview.plan.single_image_test && <FramePlan projectId={p.id} preview={preview} inspect={inspect} disabled={pending} />}
              {!!preview.image_requests && (
                <p className="vs-reply">
                  当前模型每次返回 1 张图，本次计划发送 {preview.image_requests} 次生图请求。
                  {Object.values(preview.frame_plan || {}).some((frame) => frame.mode === "first_last_frame"
                    && preview.scopes.generate_ref_images?.includes(frame.scene_index)) &&
                    "生成尾帧时会把同一镜的首帧作为参考图。"}
                </p>
              )}
              {preview.plan.nodes.includes("voiceover") && !preview.plan.settings.voiceover && (
                <p className="vs-reply">
                  {audioLabels[preview.plan.settings.audio_mode || "source"]} · 跳过旁白合成
                  {preview.plan.settings.audio_mode === "music" && !preview.plan.settings.music_key &&
                    "。导出 MP4 前请在「镜头素材」导入背景音乐。"}
                </p>
              )}
              {preview.plan.nodes.includes("voiceover") && preview.plan.settings.voiceover && (
                <label>
                  <input
                    type="checkbox"
                    checked={!!(pendingPlan ?? preview.plan).local_speech}
                    disabled={pending}
                    onChange={(e) => inspect({ ...preview.plan, local_speech: e.target.checked })}
                  />{" "}
                  使用本机语音包生成 WAV，在「分镜与时间线」中试听
                </label>
              )}
              {preview.plan.nodes.includes("generate_ref_images") && (catalog.can_configure || !!catalog.media?.images) && (
                <div className="ms-preview-limit">
                  {catalog.media?.images ? (
                    <label>
                      <input
                        type="checkbox"
                        checked={!!(pendingPlan ?? preview.plan).real_images}
                        disabled={pending}
                        onChange={(e) => inspect({ ...preview.plan, real_images: e.target.checked })}
                      />{" "}
                      本次使用真实生图（上限 {catalog.media.images} 张）
                    </label>
                  ) : <span>真实生图已关闭</span>}
                  {catalog.can_configure && (
                    <button disabled={disabled} onClick={() => setDialog("调整生图上限")}>
                      <Settings2 size={15} />调整生图上限
                    </button>
                  )}
                </div>
              )}
              {!videoOnly && videoOptions}
              {!catalog.video && !!catalog.media?.videos && preview.plan.nodes.includes("video_generation") && (
                <label>
                  <input
                    type="checkbox"
                    checked={!!(pendingPlan ?? preview.plan).real_video}
                    disabled={pending}
                    onChange={(e) => inspect({ ...preview.plan, real_video: e.target.checked })}
                  />{" "}
                  本次使用真实视频生成（上限 {catalog.media.videos} 段）
                </label>
              )}
              {preview.real_media && (
                <p className="vs-error">
                  将向已配置的供应商发送提示词和相关参考图，可能产生费用。若上次任务中断，请先核对供应商记录，避免重复提交。
                </p>
              )}
              {preview.plan.nodes.includes("video_integration") && (
                <label className="vs-field">
                  成片交付
                  <select
                    value={preview.plan.export_mode || "mock"}
                    disabled={pending}
                    onChange={(e) =>
                      inspect({ ...preview.plan, export_mode: e.target.value as Plan["export_mode"] })
                    }
                  >
                    <option value="mock">剪辑清单（无需实际视频）</option>
                    <option value="source" disabled={["music", "silent"].includes(preview.plan.settings.audio_mode || "")}>
                      导出 MP4 · 保留原声
                    </option>
                    <option value="music" disabled={preview.plan.settings.audio_mode !== "music"}>
                      导出 MP4 · 仅背景音乐
                    </option>
                    <option value="silent" disabled={preview.plan.settings.audio_mode !== "silent"}>
                      导出 MP4 · 静音
                    </option>
                    <option value="narration" disabled={!preview.plan.settings.voiceover}>
                      导出 MP4 · 使用离线配音
                    </option>
                  </select>
                </label>
              )}
              {preview.plan.export_mode && preview.plan.export_mode !== "mock" && (
                <>
                  {catalog.video && <ExportControls plan={pendingPlan ?? preview.plan} inspect={inspect} busy={disabled} />}
                  <p className="vs-reply">按时间线在本地合成。完成后在「镜头素材」中下载 MP4 和字幕。</p>
                </>
              )}
              {!!existingImages?.length && (
                <p className="ms-caution">
                  第 {existingImages.join("、")} 镜已有实际参考图。本次会替换这些镜头的结果。
                  {preview.plan.real_images ? "重新生成可能再次计费。" : "当前为模拟，执行后只会得到占位图。"}
                  原图保留在版本历史中。
                </p>
              )}
              {!!preview.plan.nodes.length && !preview.plan.tail_only && !preview.plan.source_assets?.length && (
                <label className="vs-resume">
                  <input
                    type="checkbox"
                    disabled={pending}
                    checked={!!(pendingPlan ?? preview.plan).reuse_valid}
                    onChange={(e) => {
                      inspect({ ...preview.plan, pause_after: "", reuse_valid: e.target.checked,
                        keep_existing_video: e.target.checked && !!preview.plan.keep_existing_video })
                    }}
                  />{" "}
                  复用有效结果，只补缺失和过期的镜头
                </label>
              )}
              <PreviewImpact preview={preview} label={label} />
              {preview.plan.nodes.length > 0 && !preview.plan.source_assets?.length && (
                <details className="vs-instruction">
                  <summary>本次调试指令{preview.plan.instruction ? " · 已填写" : ""}</summary>
                  <label className="vs-field">
                    附加要求
                    <textarea
                      maxLength={5000}
                      rows={3}
                      disabled={pending || preview.real_media}
                      placeholder="仅本次运行使用，适用于文本模型及参考图、视频提示词"
                      value={preview.plan.instruction || ""}
                      onChange={(e) =>
                        setPreview({ ...preview, plan: { ...preview.plan, instruction: e.target.value } })
                      }
                    />
                  </label>
                  {preview.real_media && <small>需先取消真实媒体选项再修改指令，然后重新预览。</small>}
                </details>
              )}
              {!!preview.plan.nodes.length && (
                <div className="vs-plan">
                  {preview.plan.nodes.map((key) => (
                    <div key={key}>
                      <Check size={14} />
                      <div>
                        <b>{label(key)}</b>
                        {preview.models?.[key] && <small className="ms-usage">{preview.models[key]}</small>}
                      </div>
                      <span>
                        {!preview.scopes[key]
                          ? preview.reused[key]
                            ? "复用已有版本"
                            : "无需执行"
                          : preview.scopes[key][0] === 0
                            ? "项目"
                            : preview.scopes[key].length === preview.plan.settings.scene_count
                              ? "全部镜头"
                              : "第 " + preview.scopes[key].join("、") + " 镜"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
              {preview.errors.map((e) => (
                <p key={e} className="vs-error">
                  {e}
                </p>
              ))}
              {preview.errors.some((e) => e.includes("需要先完成")) && !preview.plan.changes?.length && (
                <button
                  className="vs-secondary"
                  onClick={() => {
                    const full = [...new Set(preview.plan.nodes.flatMap((key) => upstream(steps, key)))]
                    inspect({ ...preview.plan, nodes: full, reuse_valid: true, pause_after: "" })
                  }}
                >
                  查看包含上游的计划
                </button>
              )}
              {Object.keys(preview.scopes).length > 1 && (
                <label className="vs-field">
                  执行断点
                  <select
                    disabled={pending}
                    value={preview.plan.pause_after}
                    onChange={(e) => inspect({ ...preview.plan, pause_after: e.target.value })}
                  >
                    <option value="">运行至本次计划结束</option>
                    {Object.keys(preview.scopes)
                      .slice(0, -1)
                      .map((key) => (
                        <option value={key} key={key}>
                          {label(key)}后暂停
                        </option>
                      ))}
                  </select>
                </label>
              )}
              <div className="vs-foot">
                <span>
                  {preview.real_media
                    ? preview.plan.real_video && preview.video_plan ? "视频预估 " + money(preview.video_plan.estimated_fen)
                      + (preview.plan.real_images ? " · 图片另计" : "") : "本次含付费媒体任务"
                    : Object.keys(preview.models || {}).length
                      ? "所列模型会执行真实请求，可能计费"
                      : preview.plan.export_mode && preview.plan.export_mode !== "mock"
                        ? "本地渲染 · 无外部生成请求"
                        : "本次执行不调用外部模型"}
                </span>
                <button
                  className="vs-primary"
                  disabled={
                    disabled ||
                    (!!preview.models_revision && preview.models_revision !== catalog.models_revision) ||
                    !!preview.errors.length || (preview.real_media && !preview.confirmation) ||
                    (!Object.keys(preview.scopes).length && !preview.plan.changes?.length && !preview.plan.configure_frames)
                  }
                  onClick={() => perform(() => run(preview.plan, preview.confirmation, preview.models_revision))}
                >
                  <Play size={15} />
                  {preview.plan.configure_frames ? "保存参考帧设置" : preview.real_media
                    ? "确认并提交付费任务"
                    : Object.keys(preview.scopes).length
                      ? "开始执行"
                      : preview.plan.changes?.length
                        ? "保存改动"
                        : "没有待执行步骤"}
                </button>
              </div>
            </>
          )}
          {dialog === "版本历史" && (
            <>
              <div className="vs-history">
                {versions.map((v) => (
                  <div key={v.revision}>
                    <Clock3 size={14} />
                    <div>
                      <b>
                        v{v.revision} · {v.label}
                      </b>
                      <br />
                      <small>{new Date(v.created).toLocaleString()}</small>
                    </div>
                    <div className="vs-history-actions">
                      {v.revision !== p.revision && (
                        <button
                          className="vs-secondary"
                          disabled={pending}
                          onClick={() =>
                            perform(async () => {
                              setCompare(await call<Project>(path + "/versions/" + v.revision))
                              setDialog("版本对比")
                            })
                          }
                        >
                          对比
                        </button>
                      )}
                      <button
                        className="vs-secondary"
                        disabled={disabled || v.revision === p.revision}
                        onClick={() => service("restore/" + v.revision)}
                      >
                        {v.revision === p.revision ? "当前" : "恢复"}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <span>恢复将创建新版本，已保存的版本仍然保留。</span>
            </>
          )}
          {(dialog === "项目参数" || dialog === "新建项目") && (
            <ProjectForm
              key={dialog}
              project={dialog === "项目参数" ? p : undefined}
              catalog={catalog}
              useLLM={dialog === "项目参数" && useLLM}
              disabled={disabled}
              onSave={async (settings, textEnabled) => {
                if (dialog === "新建项目") {
                  await create(settings.user_request.slice(0, 60), settings, {
                    textRevision: textEnabled ? catalog.models_revision : undefined,
                  })
                } else {
                  update(await call<Project>(path + "/settings", { revision: p.revision, settings }))
                  setLLM(textEnabled, catalog.models_revision)
                  setScenes([])
                }
                setDialog("")
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </main>
  )
}
