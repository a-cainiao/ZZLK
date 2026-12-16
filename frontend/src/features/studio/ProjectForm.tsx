import { useEffect, useRef, useState } from "react"
import { ChevronDown, Download, LoaderCircle, SlidersHorizontal, Sparkles } from "lucide-react"
import { audioLabels, call, type Catalog, type DesignSources, type DesignValues, type FrameStrategy,
  type ModelCall, type Project, type Settings } from "./client"
import { ModelCalls } from "./Debug"
import { StrategyOptions } from "./FrameStrategy"
import "./project-form.css"

type Props = {
  project?: Project
  catalog: Catalog
  useLLM: boolean
  disabled: boolean
  onSave: (settings: Settings, llm: boolean) => Promise<void>
}
type Design = {
  values: DesignValues
  sources: DesignSources
  suggestion?: Partial<DesignValues>
  calls?: ModelCall[]
}
const labels = { duration_seconds: "总时长", scene_count: "镜头数", ratio: "画幅", audio_mode: "声音",
  style: "画面风格", audience: "目标观众" }
const keys = Object.keys(labels) as (keyof DesignValues)[]
const origins = { manual: "手动", ai: "AI 建议", text: "来自要求", local: "本地建议" }

function savedDesign(s: Settings): Design {
  const values = { duration_seconds: s.duration_seconds, scene_count: s.scene_count, ratio: s.ratio,
    audio_mode: s.audio_mode ?? (s.voiceover ? "narration" : "source"), style: s.style || "", audience: s.audience || "" }
  return { values, sources: Object.fromEntries(keys.map((key) => [key, s.design_sources?.[key] || "manual"])) }
}

function withAudio(saved: Design, result: Design): Design {
  return { ...result, values: { ...saved.values, audio_mode: result.values.audio_mode },
    sources: { ...saved.sources, audio_mode: result.sources.audio_mode } }
}

export function ProjectForm({ project, catalog, useLLM, disabled, onSave }: Props) {
  const initial = useRef(project?.settings).current
  const [saved] = useState(() => initial && savedDesign(initial))
  const [topic, setTopic] = useState(initial?.user_request || "")
  const [requirements, setRequirements] = useState(initial?.requirements || "")
  const [frame, setFrame] = useState<FrameStrategy>(initial?.frame_mode || (catalog.supports_shot_design ? "auto" : "first_frame_only"))
  const [frames, setFrames] = useState(initial?.frame_overrides || {})
  const [text, setText] = useState(useLLM)
  const [manual, setManual] = useState<Record<string, string>>(() => !saved ? {} :
    Object.fromEntries(keys.filter((key) => saved.sources[key] === "manual").map((key) => [key, String(saved.values[key])])))
  const [customize, expand] = useState(!!project)
  const [scope, setScope] = useState<"saved" | "audio" | "all">(saved ? "saved" : "all")
  const [estimate, show] = useState<Design | undefined>(saved)
  const [ai, setAI] = useState<Design>()
  const [error, fail] = useState("")
  const [working, wait] = useState(false)
  const sequence = useRef(0)
  const locked = disabled || working
  const needAI = text && catalog.llm_enabled && scope !== "saved" && !ai &&
    (!estimate || (scope === "audio" ? estimate.sources.audio_mode === "local" :
      Object.values(estimate.sources).includes("local")))
  const overrides = Object.fromEntries(Object.entries(manual).filter(([, v]) => v.trim()).map(([k, v]) =>
    [k, k === "duration_seconds" || k === "scene_count" ? Number(v) : v]))
  const input = JSON.stringify({ user_request: topic.trim(), requirements: requirements.trim(), overrides,
    suggestion: ai?.suggestion })
  function invalidate(clearAI = false, audioOnly = false) {
    sequence.current++
    fail("")
    setScope(audioOnly ? "audio" : "all")
    show(undefined)
    if (clearAI) setAI(undefined)
    else if (scope !== "all" && !ai && saved && Object.values(saved.sources).includes("ai")) {
      setAI({ ...saved, suggestion: Object.fromEntries(keys.filter((k) => saved.sources[k] === "ai")
        .map((k) => [k, saved.values[k]])) })
    }
  }
  function change(key: keyof DesignValues, value: string) {
    // Legacy projects can have a blank style or audience. Resolving these while changing
    // the soundtrack would reset approved storyboards and images.
    invalidate(false, key === "audio_mode" && scope !== "all")
    setManual({ ...manual, [key]: value })
  }
  useEffect(() => {
    if (estimate || scope === "saved" || !topic.trim()) return
    const id = ++sequence.current
    // Typing only asks the local rules. Explicit submission is the only paid path.
    const timer = window.setTimeout(async () => {
      try {
        const result = await call<Design>("/project-design", JSON.parse(input), undefined, catalog.models_revision)
        if (sequence.current === id) show(scope === "audio" && saved ? withAudio(saved, result) : result)
      } catch (e) {
        if (sequence.current === id) fail(e instanceof Error ? e.message : "规划失败")
      }
    }, 250)
    return () => {
      window.clearTimeout(timer)
      if (sequence.current === id) sequence.current++
    }
  }, [input, scope, saved, estimate, topic, requirements, manual, catalog.models_revision])

  async function submit() {
    if (locked || !topic.trim() || !estimate) return
    sequence.current++
    wait(true)
    fail("")
    try {
      if (needAI) {
        const result = await call<Design>("/project-design", { ...JSON.parse(input), use_llm: true },
          undefined, catalog.models_revision)
        show(scope === "audio" && saved ? withAudio(saved, result) : result)
        setAI(result)
        return
      }
      const values = estimate.values
      const remaining = Object.fromEntries(Object.entries(frames).filter(([id]) => +id <= values.scene_count))
      const videoOverrides = Object.fromEntries(Object.entries(initial?.video_overrides || {})
        .filter(([id]) => +id <= values.scene_count))
      await onSave({ ...initial, ...values, voiceover: values.audio_mode === "narration",
        user_request: finalTopic, requirements: finalRequirements, design_sources: estimate.sources,
        frame_mode: frame, frame_overrides: remaining, ...(initial?.video_overrides && { video_overrides: videoOverrides }) },
        text && catalog.llm_enabled)
    } catch (e) {
      fail(e instanceof Error ? e.message : "保存失败")
    } finally {
      wait(false)
    }
  }

  const values = estimate?.values
  const finalTopic = initial && topic === initial.user_request ? topic : topic.trim()
  const finalRequirements = initial && requirements === initial.requirements ? requirements : requirements.trim()
  const resets = initial && project && Object.keys(project.outputs).length > 0 && values &&
    (finalTopic !== initial.user_request || finalRequirements !== (initial.requirements || "") ||
      keys.some((k) => k !== "audio_mode" && values[k] !== saved?.values[k]))
  return (
    <fieldset className="project-form" disabled={locked}>
      <label className="vs-field">
        创作主题
        <textarea rows={3} maxLength={4000} value={topic} aria-label="创作主题"
          placeholder="例如，做一支 30 秒的茶叶宣传片，面向年轻上班族，水墨风格，只要背景音乐"
          onChange={(e) => { invalidate(true); setTopic(e.target.value) }} />
      </label>
      <label className="vs-field">
        项目创作约束（选填）
        <textarea rows={2} maxLength={2000} value={requirements} aria-label="项目创作约束"
          placeholder="补充时长、镜头数、画幅、受众或声音要求，未指定的项目自动规划"
          onChange={(e) => { invalidate(true); setRequirements(e.target.value) }} />
      </label>
      <section className="pf-review">
        <div className="pf-heading">
          <b><Sparkles size={15} />{scope === "saved" ? "当前方案" : "自动规划"}</b>
          <button type="button" aria-expanded={customize} onClick={() => expand(!customize)}>
            <SlidersHorizontal size={14} />手动调整<ChevronDown size={14} />
          </button>
        </div>
        {values ? <div className="pf-values" aria-live="polite">
          {keys.map((key) => (
            <div key={key} className={key === "style" || key === "audience" ? "pf-wide" : ""}>
              <span>{labels[key]}<small>{origins[estimate.sources[key] || "manual"]}</small></span>
              <strong>{key === "audio_mode" ? audioLabels[values.audio_mode] :
                key === "duration_seconds" ? values.duration_seconds + " 秒" :
                key === "scene_count" ? values.scene_count + " 镜" : values[key] || "未指定"}</strong>
            </div>
          ))}
        </div> : <p>{!topic.trim() ? "只填主题即可。时长、镜头数、画幅、声音、风格和观众将根据要求确定。" :
          error ? "请检查创作要求或手动设置。" : "正在读取你的要求…"}</p>}
        {values?.audio_mode === "music" && <p>不安排旁白。可在「镜头素材」导入音乐，导出时替换片段原声。</p>}
      </section>
      {customize && <div className="pf-custom">
        <div className="pf-heading">
          <span>只填写要固定的项，手动设置优先。</span>
          <button type="button" onClick={() => { invalidate(true); setManual({}) }}>全部改为自动</button>
        </div>
        <div className="vs-meta">
          {(["duration_seconds", "scene_count"] as const).map((key) => (
            <label className="vs-field" key={key}>
              {key === "duration_seconds" ? "总时长（秒）" : "镜头数"}
              <input type="number" min={1} max={key === "duration_seconds" ? 1800 : 60} placeholder="自动"
                value={manual[key] || ""} onChange={(e) => change(key, e.target.value)} />
            </label>
          ))}
          <label className="vs-field">
            画幅
            <select value={manual.ratio || ""} onChange={(e) => change("ratio", e.target.value)}>
              <option value="">自动</option>
              {["9:16", "16:9", "1:1"].map((r) => <option key={r}>{r}</option>)}
            </select>
          </label>
        </div>
        <div className="vs-style-fields">
          {(["style", "audience"] as const).map((key) => (
            <label className="vs-field" key={key}>
              {labels[key]}
              <input maxLength={key === "style" ? 400 : 200} placeholder="自动"
                value={manual[key] || ""} onChange={(e) => change(key, e.target.value)} />
            </label>
          ))}
        </div>
      </div>}
      <div className="vs-style-fields">
        <label className="vs-field">
          声音模式
          <select value={manual.audio_mode || ""} onChange={(e) => change("audio_mode", e.target.value)}>
            <option value="">自动判断</option>
            {Object.entries(audioLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select>
        </label>
        <label className="vs-field">
          参考图模式
          <select value={frame} onChange={(e) => setFrame(e.target.value as FrameStrategy)}>
            <StrategyOptions auto={!!catalog.supports_shot_design} />
          </select>
        </label>
      </div>
      {!!Object.keys(frames).length && <button className="vs-secondary" onClick={() => setFrames({})}>
        清除 {Object.keys(frames).length} 镜的单独设置，全部跟随项目
      </button>}
      {catalog.llm_enabled ? <label className="pf-llm">
        <input type="checkbox" checked={text} onChange={(e) => setText(e.target.checked)} />{" "}
        本项目使用真实文本模型（当前标签页，可能计费）
      </label> : <small>当前使用本地规则。可在「设置」启用文本模型，让 AI 判断未指定的参数。</small>}
      {needAI && <p className="ms-caution">点击「AI 规划并预览」会向{catalog.text_model || "已配置的文本模型"}发送创作要求与固定参数，可能计费。预览后再保存，不生成图片或视频。</p>}
      <ModelCalls calls={ai?.calls} label="项目参数规划" />
      {resets && <p className="ms-caution">创作参数已变。保存将重置现有制作结果，可从版本历史恢复。</p>}
      {error && <div role="alert" className="vs-error">{error}</div>}
      <div className="vs-foot">
        {project ? <a download={project.title + ".json"} href={"data:application/json;charset=utf-8," + encodeURIComponent(
          JSON.stringify({ title: project.title, settings: project.settings, origins: project.origins,
            assets: project.assets, memory: project.memory, locks: project.locks,
            outputs: project.outputs, status: project.status, valid: project.valid }, null, 2))}>
          <Download size={15} />导出工程 JSON
        </a> : <small>创建项目不会启动制作流程</small>}
        <button type="button" className="vs-primary" disabled={locked || !topic.trim() || !estimate} onClick={submit}>
          {working && <LoaderCircle size={14} className="animate-spin" />}
          {needAI ? "AI 规划并预览" : project ? "保存参数" : "创建项目"}
        </button>
      </div>
    </fieldset>
  )
}
