import { useRef, useState } from "react"
import { Braces, Check, Copy, Inbox, Pencil, Play, TriangleAlert } from "lucide-react"
import { StepIcon, StepStatus, type Step } from "./Canvas"
import { frameKey, ReferencePreview } from "./ReferencePreview"
import { frameLabels } from "./FrameStrategy"
import { AssetChecklist, type CardAction } from "./AssetList"
import { audioLabels, textSteps, type AssetRequirement, type AudioMode, type ElementItem, type Project, type ShotDesign, type TextOrigin } from "./client"
import "./inspector.css"

type InspectorProps = {
  project: Project
  onLibrary: (item?: AssetRequirement, action?: CardAction) => void
  step: Step
  definition?: Step[]
  origins: Record<string, TextOrigin>
  textHint?: string
  onTrace: (revision: number) => void
  disabled: boolean
  onEdit: (node: string, value: unknown) => Promise<void>
  onRun: (id: string) => void
  onVideo?: () => void
  onTakes?: () => void
  onReviewShot: (i: number) => void
  onTask: () => void
}

type Draft = { original: string; text: string; error?: string }
const tabs = ["输入", "产物", "日志", "验收"] as const
const editable = new Set(["outline_gen", "story_gen", "storyboard", "asset_binding"])
const labels: Record<string, string> = {
  user_request: "创作要求",
  duration_seconds: "总时长",
  scene_count: "镜头数",
  ratio: "画幅",
  frame_mode: "参考帧",
  voiceover: "配音",
  audio_mode: "声音模式",
  music_name: "背景音乐",
  type: "类别",
  name: "名称",
  description: "描述",
  concept: "创意主张",
  hook: "开场",
  visual_style: "画面风格",
  sound_design: "声音设计",
  ending: "结尾",
  style: "风格",
  audience: "目标观众",
  duration: "时长",
  dialogue_or_voiceover: "台词",
  sfx: "音效",
  caption: "字幕",
  scene: "场景",
  shot_type: "景别",
  camera_movement: "运镜",
  title: "标题",
  visual_action: "动作",
  first_frame_url: "首帧",
  last_frame_url: "尾帧",
  video_url: "片段",
  audio_url: "音频",
  visual_check: "画面",
  passed: "通过",
  checks: "检查项",
  text: "文案",
  direction: "指导",
  start: "起点",
  end: "终点",
  audio: "音轨",
  clip: "片段",
  clip_in: "原片入点",
  missing_shots: "待补原片",
  format: "格式",
  simulated: "模拟",
  assets: "素材",
  bindings: "绑定",
  tracks: "轨道",
  delivery: "交付",
  storyboard: "分镜",
  ai_visual_prompt: "提示词",
  keywords: "关键词",
  aliases: "别名",
  first_frame_intent: "首帧意图",
  last_frame_intent: "尾帧意图",
  motion_between_frames: "帧间动作",
  matched_elements: "要素",
  requirements: "要求",
  editing_note: "剪辑",
  post_production_notes: "后期",
  shot_function: "镜头作用",
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function fieldText(key: string, value: unknown): string {
  if (typeof value === "boolean") return value ? "是" : "否"
  if (["start", "end", "clip_in", "duration", "duration_seconds"].includes(key)) return value + " 秒"
  if (key === "missing_shots" && Array.isArray(value)) return "第 " + value.join("、") + " 镜"
  if (key === "clip" && String(value).startsWith("mock://missing/")) return "保留时长，待补原片"
  if (key === "frame_mode") return frameLabels[value as keyof typeof frameLabels] || String(value)
  if (key === "audio_mode") return audioLabels[value as AudioMode] || String(value)
  if (key === "type") {
    const types: Record<string, string> = { scene: "场景", role: "角色", object: "道具" }
    return types[String(value)] ?? String(value)
  }
  if (Array.isArray(value)) {
    return value
      .map((item) =>
        isObject(item)
          ? String(item.name ?? item.id) +
            (item.version && typeof item.id === "string" && /^[a-f0-9]{32}$/.test(item.id) ? " v" + item.version : "") +
            (item.look ? " · " + item.look : "") +
            (Array.isArray(item.references) ? (item.references.length ?
              "（" + item.references.map((r) => r.view || "基准图").join("、") + "）" : "（仅文字）") : "")
          : String(item)
      )
      .join("、")
  }
  return String(value)
}

function Fields({ item }: { item: Record<string, unknown> }) {
  return (
    <dl className="inspect-fields">
      {Object.entries(item).map(([key, value]) => {
        if (!labels[key] || value == null || value === "" || isObject(value)) return null
        if (key === "voiceover" && item.audio_mode) return null
        if (Array.isArray(value) && !value.length && key !== "assets") return null
        if (["visual_action", "ai_visual_prompt"].includes(key) && value === item.description) return null
        if (["first_frame_url", "last_frame_url"].includes(key) && frameKey(value)) return null
        if (key === "tracks" || key === "storyboard" || (key === "assets" && item.simulated)) return null
        return (
          <div key={key}>
            <dt>{labels[key]}</dt>
            <dd>{fieldText(key, value) || "未绑定"}</dd>
          </div>
        )
      })}
    </dl>
  )
}

function Artifact({ value, projectId, designs, elements }: { value: unknown; projectId?: string;
  designs?: ShotDesign[]; elements?: ElementItem[] }) {
  if (typeof value === "string") return <p className="inspect-script">{value}</p>
  if (Array.isArray(value)) {
    if (!value.length) return <p>此步骤没有返回条目。</p>
    return (
      <div className="inspect-items">
        {value.map((row, index) => {
          if (!isObject(row)) return <p key={index}>{String(row)}</p>
          const title = String(row.title || row.name || row.text || row.description || "")
          const frames = [frameKey(row.first_frame_url), frameKey(row.last_frame_url)]
          const design = designs?.find((s) => s.scene_index === row.scene_index)
          return (
            <details key={index} open={index === 0}>
              <summary>
                {row.scene_index != null && <b>第 {String(row.scene_index)} 镜</b>}
                {row.source === "missing" && <small className="pr-warning">缺原片</small>}
                <span>{title}</span>
                {row.duration != null && <small>{String(row.duration)}s</small>}
              </summary>
              {design && (
                <div className="inspect-design">
                  <b>{frameLabels[design.mode]} · {design.count} 张</b>
                  <span>{design.reason}</span>
                  {design.mode !== design.recommended && <div>建议{frameLabels[design.recommended]} · {design.advice}</div>}
                  <div>要素 · {(design.asset_names || elements?.filter((e) => design.elements.includes(e.id)).map((e) => e.name))?.join("、") || "未关联"}</div>
                  {!!design.reference_count && <div>已有基准图 {design.reference_count} 张</div>}
                </div>
              )}
              {projectId && frames.some(Boolean) && (
                <div className="ref-list">
                  {frames.map((key, i) => key && (
                    <ReferencePreview key={key + i} imageKey={key} projectId={projectId}
                      title={"第 " + row.scene_index + " 镜" + (i ? "尾帧" : "首帧")} />
                  ))}
                </div>
              )}
              <Fields item={row} />
            </details>
          )
        })}
      </div>
    )
  }
  if (isObject(value)) {
    return (
      <>
        <Fields item={value} />
        {isObject(value.delivery) && <Artifact value={value.delivery} />}
        {Array.isArray(value.tracks) && <Artifact value={value.tracks} />}
        {Array.isArray(value.storyboard) && (
          <details>
            <summary>分镜清单</summary>
            <Artifact value={value.storyboard} />
          </details>
        )}
        {value.simulated === true && Array.isArray(value.assets) && (
          <details>
            <summary>素材清单</summary>
            <Artifact value={value.assets} />
          </details>
        )}
      </>
    )
  }
  return <p>暂无内容</p>
}

function DataView({ data, children }: { data: unknown; children: React.ReactNode }) {
  const [raw, setRaw] = useState(false)
  const [notice, setNotice] = useState("")
  const area = useRef<HTMLTextAreaElement>(null)
  const text = JSON.stringify(data, null, 2)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setNotice("已复制")
    } catch {
      setRaw(true)
      setNotice("请手动复制")
      requestAnimationFrame(() => area.current?.select())
    }
  }
  return (
    <>
      <div className="inspect-controls">
        <button type="button" onClick={() => setRaw(!raw)} aria-pressed={raw}>
          <Braces size={14} />
          {raw ? "返回预览" : "查看 JSON"}
        </button>
        <button type="button" onClick={copy} aria-live="polite">
          {notice === "已复制" ? <Check size={13} /> : <Copy size={13} />}
          {notice || "复制 JSON"}
        </button>
      </div>
      {raw ? (
        <textarea className="inspect-raw" ref={area} aria-label="原始 JSON" value={text} readOnly />
      ) : (
        children
      )}
    </>
  )
}

function StepReview({project: p, step, onReviewShot, onTask}: Pick<InspectorProps, "project" | "step" | "onReviewShot" | "onTask">) {
  const id = step.id
  const target = id === "quality_check" ? "video_generation" : id
  const task = p.director_task
  const check = task?.checks.find(c => c.node === id || (!c.node && c.label === step.label))
  const findings = task?.findings.filter(f => f.node === id) || []
  const history = (p.reviews || []).filter(r => r.target === target).reverse()
  const locked = p.locks[target] || []
  const pending = ["generate_ref_images", "video_generation"].includes(target) && p.review.pending_receipts
  const media = ["generate_ref_images", "video_generation", "voiceover", "video_integration"].includes(target)
  const shots = media && p.status.storyboard === "success" ? p.outputs.storyboard || [] : []
  const verdicts = {approved: "人工通过", rejected: "已退回", clear: "撤销意见"}
  const reused = task?.reused[id] || []
  return <>
    <section>
      <h3>当前版本 · v{p.revision}</h3>
      {check ? <p>{check.passed ? "导演检查通过" : "待完成导演检查"}
        {!!check.missing?.length && check.missing[0] !== 0 && " · 第 " + check.missing.join("、") + " 镜"}</p>
        : <p>本步骤暂无导演验收结果。</p>}
      {!!reused.length && task?.status !== "stale" && <p>本轮复用{reused[0] === 0 ? "全片结果" : "第 " + reused.join("、") + " 镜"}</p>}
      {!!locked.length && <p>锁定保护 · 第 {locked.join("、")} 镜</p>}
      {findings.map((row, n) => <p className={row.resolved ? "" : "inspect-warning"} key={n}>
        v{row.revision} · {row.detail}{row.resolved ? " · 已复核" : " · 待处理"}</p>)}
      {pending && !!pending.length && <p className="inspect-warning">第 {pending.join("、")} 镜存在待核对的媒体请求。</p>}
      {(task || pending && !!pending.length) && <button className="vc-link" onClick={onTask}>查看任务与费用</button>}
    </section>
    {!!shots.length && <section>
      <h3>{target === "video_integration" ? "交付验收" : "逐镜复核"}</h3>
      {target === "video_integration" ? <p>
        {p.status.video_integration !== "success" ? "暂无有效交付物" : !p.outputs.video_integration?.video_key
          ? "剪辑清单 · 未导出 MP4" : <>
            {p.outputs.video_integration.review ? verdicts[p.outputs.video_integration.review.verdict] : "成片待验收"}
            <button className="vc-link" onClick={() => onReviewShot(shots[0].scene_index)}>打开成片</button>
          </>}
      </p> : shots.map(({scene_index: i}) => {
        const report = p.valid.quality_check?.includes(i) ? p.outputs.quality_check?.find(r => r.scene_index === i) : undefined
        const row = target === "voiceover" ? p.outputs.voiceover?.find(r => r.scene_index === i)
          : target === "generate_ref_images" ? p.outputs.generate_ref_images?.find(r => r.scene_index === i)
          : p.outputs.video_generation?.find(r => r.scene_index === i)
        const actual = row && ("video_url" in row ? p.review.local_clips.includes(i)
          : "audio_url" in row ? row.audio_url.startsWith("studio-speech://") : !!frameKey(row.first_frame_url))
        const state = target === "voiceover" && p.review.missing_speech?.includes(i) ? "试听文件异常" :
            target === "video_generation" && p.review.unavailable_clips?.includes(i) ? "原片文件异常" :
          !p.valid[target]?.includes(i) ? row ? "待更新" : "待准备" :
          !actual ? target === "voiceover" ? "无试听文件" : target === "video_generation" ? "缺原片" : "无实际参考帧"
            : target === "video_generation" && p.review.outdated_reviews?.includes(i) ? "剪辑变更，待重审"
            : row?.review ? verdicts[row.review.verdict] : "未人工审阅"
        return <div className="inspect-review" key={i}>
          <button type="button" onClick={() => onReviewShot(i)} aria-label={"查看第 " + i + " 镜素材"}>
            <b>第 {i} 镜</b><span>{state} ›</span>
          </button>
          {target === "video_generation" && report && !p.review.unavailable_clips?.includes(i) && <small>
            结构通过 · {report.file_status === "passed" ? "文件可解码" : report.file_status === "failed" ?
              "文件检查失败" : report.file_status === "simulated" ? "模拟记录" : "未检查文件"}
            {report.warnings?.map(w => <span key={w}>{w}</span>)}
          </small>}
          {p.valid[target]?.includes(i) && row?.review?.note && <small>{row.review.note}</small>}
        </div>
      })}
    </section>}
    {!!history.length && <section><h3>历次人工意见</h3>
      {history.map(r => <p key={r.revision}>v{r.revision} · {r.scene_index ? "第 " + r.scene_index + " 镜" : "成片"} · {verdicts[r.verdict]}
        {r.note && " · " + r.note}</p>)}
    </section>}
  </>
}

export function Inspector({
  project,
  onLibrary,
  step,
  origins,
  textHint,
  disabled,
  onEdit,
  onRun,
  onVideo,
  onTakes,
  onReviewShot,
  onTask,
  onTrace,
  definition,
}: InspectorProps) {
  const { id: projectId, element_catalog: elements, shot_design: designs, asset_plan: requirements = [],
    outputs, status, logs, settings } = project
  const [chosenTab, setTab] = useState<(typeof tabs)[number]>()
  const [drafts, setDrafts] = useState<Record<string, Draft | undefined>>({})
  const [saving, setSaving] = useState(false)
  const id = step.id
  const current = status[id] ?? "idle"
  const output = outputs[id]
  const tab = chosenTab ?? (output == null && current === "idle" ? "输入" : "产物")
  const inputs = step.deps.length ? Object.fromEntries(step.deps.map((k) => [k, outputs[k] ?? null])) : settings
  const history = logs.filter((entry) => entry.node === id).reverse()
  const origin = origins[id]
  const fromLocalShots = id === "asset_binding" && origins.storyboard === "local" && current === "success"
  const model = history.find((entry) => entry.status === "success")?.model
  const draft = drafts[id]
  const text = output == null ? "" : typeof output === "string" ? output : JSON.stringify(output, null, 2)
  const canImport = id === "outline_gen" || id === "story_gen"
  const canEdit = canImport || (editable.has(id) && ["success", "partial"].includes(current) && output != null)
  const busy = disabled || saving
  const changed = draft && draft.original !== text
  function updateDraft(value?: Draft) {
    setDrafts((previous) => ({ ...previous, [id]: value }))
  }
  async function save() {
    if (!draft || busy || changed || !canEdit) return
    try {
      if (!draft.text.trim()) throw new Error("请填写内容。")
      const next = Array.isArray(output) ? JSON.parse(draft.text) : draft.text
      if (Array.isArray(output) && !Array.isArray(next)) throw new Error("请保留 JSON 数组格式。")
      setSaving(true)
      await onEdit(id, next)
      updateDraft()
    } catch (error) {
      updateDraft({
        ...draft,
        error:
          error instanceof SyntaxError
            ? "JSON 格式有误，请检查括号和引号。"
            : error instanceof Error
              ? error.message
              : "保存失败，请重试。",
      })
    } finally {
      setSaving(false)
    }
  }

  return (
    <aside className="studio-inspector" aria-label="步骤详情">
      <div className="inspect-header">
        <div>
          <StepIcon step={step} />
          <div>
            <h2>{step.label}</h2>
            <small>
              {step.agent} · {step.scope === "scene" ? "按镜头" : "全片"}
            </small>
          </div>
          <StepStatus status={current} origin={origin} />
        </div>
        <p>{step.description}</p>
        {id === "video_generation" && onVideo && <div className="vc-node">
          <button type="button" className="vs-secondary" disabled={busy} onClick={onVideo}>视频规格 · {step.summary}</button>
          {onTakes && !!project.outputs.video_generation?.length &&
            <button type="button" className="vc-link" onClick={onTakes}>查看版本</button>}
        </div>}
        {step.deps.length > 0 && (
          <div className="inspect-deps">
            {step.deps.map((parent) => {
              const n = definition?.findIndex((s) => s.id === parent) ?? -1
              return <span key={parent}>{n >= 0 && String(n + 1).padStart(2, "0")} {definition?.[n]?.label || parent}</span>
            })}
            <span>→</span><b>{step.label}</b>
          </div>
        )}
      </div>
      <div className="inspect-tabs">
        {tabs.map((name) => (
          <button key={name} type="button" aria-pressed={tab === name} onClick={() => setTab(name)}>
            {name}
            {name === "产物" && draft ? " •" : ""}
          </button>
        ))}
      </div>
      <div key={id + tab} className="inspect-content">
        {tab === "验收" && <StepReview project={project} step={step} onReviewShot={onReviewShot} onTask={onTask}/>}
        {(tab === "输入" || tab === "产物") && ["asset_binding", "key_elements"].includes(id) && !draft && (
          <section>
            <button className="vs-secondary" onClick={() => onLibrary()}>管理角色与场景</button>
            {id === "asset_binding" && designs?.map((d) => d.binding_issues?.length ?
              <p key={d.scene_index} className="vs-error">第 {d.scene_index} 镜 · {d.binding_issues.join("，")}</p> : null)}
            {!!requirements.length && <details open>
              <summary>剧本清单 · {requirements.filter((r) => r.status === "ready").length} / {requirements.length} 项有基准图</summary>
              <AssetChecklist project={project} open={onLibrary} disabled={busy} />
            </details>}
          </section>
        )}
        {tab === "输入" && (
          <DataView data={inputs ?? {}}>
            {step.deps.length ? (
              step.deps.map((key) => (
                <section key={key}>
                  <h3>
                    {definition?.find((s) => s.id === key)?.label ?? key}
                    <StepStatus status={status[key]} origin={origins[key]} />
                  </h3>
                  {outputs[key] != null ? <Artifact projectId={projectId} value={outputs[key]} /> : <p>请先运行此上游步骤。</p>}
                </section>
              ))
            ) : settings ? (
              <Artifact value={settings} />
            ) : (
              <p>使用项目中的主题和制作参数。</p>
            )}
          </DataView>
        )}
        {tab === "产物" && (
          <>
            {output != null && !draft && (origin || fromLocalShots) && (
              <div className="inspect-origin" data-local={origin === "local" || fromLocalShots}>
                {(origin === "local" || fromLocalShots) && <>
                  <strong>{fromLocalShots ? "按本地分镜样稿匹配素材" : "本地样稿"}</strong>
                  <p>{fromLocalShots ? "上游分镜未调用文本模型。" : "此步骤使用本地模板，未调用文本模型。"}{textHint}</p>
                </>}
                {origin === "model" && <strong>文本模型生成{model && " · " + model}</strong>}
                {origin === "manual" && <strong>手动导入或编辑的内容</strong>}
                {origin === "mixed" && <strong>分镜包含手动修改或不同批次的结果。</strong>}
              </div>
            )}
            {current === "stale" && (
              <p className="inspect-warning">
                <TriangleAlert size={14} />
                上游已更新。下方为上次产物。
              </p>
            )}
            {current === "partial" && <p className="inspect-warning">部分镜头尚未运行或需要更新。</p>}
            {current === "failed" && (
              <p className="inspect-warning">{history[0]?.detail || "运行失败，请查看日志。"}</p>
            )}
            {draft ? (
              <div className="inspect-editor">
                <p>
                  {Array.isArray(output)
                    ? "编辑 JSON 时请保留镜号和总时长。"
                    : "修改后，相关下游步骤需要重新运行。"}
                </p>
                <textarea
                  aria-label="编辑产物"
                  value={draft.text}
                  disabled={busy}
                  spellCheck={false}
                  className={Array.isArray(output) ? "inspect-raw" : ""}
                  onChange={(event) => updateDraft({ ...draft, text: event.target.value, error: "" })}
                />
                {(changed || !canEdit || draft.error) && (
                  <p className="inspect-warning" role="alert">
                    {changed || !canEdit ? "当前产物已变化，复制草稿后请取消编辑并刷新。" : draft.error}
                  </p>
                )}
                <div className="inspect-controls">
                  <button type="button" disabled={saving} onClick={() => updateDraft()}>
                    取消编辑
                  </button>
                  <button
                    type="button"
                    disabled={busy || changed || !canEdit || draft.text === text}
                    onClick={save}
                  >
                    {saving ? "正在保存" : "保存修改"}
                  </button>
                </div>
              </div>
            ) : output != null ? (
              <DataView data={output}>
                <Artifact projectId={projectId} value={output} designs={id === "storyboard" ? designs : undefined} elements={elements} />
              </DataView>
            ) : (
              <div className="inspect-empty">
                <Inbox size={27} />
                <strong>{current === "running" ? "步骤运行中" : "尚无产物"}</strong>
                <p>运行后可在这里查看{step.label}的结果。</p>
              </div>
            )}
          </>
        )}
        {tab === "日志" &&
          (history.length ? (
            <DataView data={history}>
              {history.map((entry, index) => (
                <section key={index}>
                  <h3>
                    {entry.agent} · {entry.duration_ms} ms
                    <StepStatus status={entry.status} />
                  </h3>
                  {entry.model ? <p>{entry.model}</p> : entry.model === "" && !entry.calls?.length &&
                    textSteps.includes(id) && entry.status === "success" && <p>本地样稿 · 未调用文本模型</p>}
                  <p>{entry.detail}</p>
                  {frameKey(entry.recovered_image) && (
                    <ReferencePreview projectId={projectId} imageKey={frameKey(entry.recovered_image)}
                      title={"第 " + entry.scope?.[0] + " 镜已保存的参考图"} />
                  )}
                  {entry.revision && (
                    <div className="inspect-controls">
                      <button type="button" onClick={() => onTrace(entry.revision!)}>
                        查看 v{entry.revision} 输入和变更
                      </button>
                    </div>
                  )}
                </section>
              ))}
            </DataView>
          ) : (
            <div className="inspect-empty">
              <Inbox size={27} />
              暂无本步骤的运行记录
            </div>
          ))}
      </div>
      <div className="inspect-footer">
        {canEdit && !draft && (tab === "产物" || (canImport && !output)) && (
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setTab("产物")
              updateDraft({ original: text, text })
            }}
          >
            <Pencil size={14} />
            {output ? "编辑" : "粘贴文本"}
          </button>
        )}
        <button type="button" className="inspect-run" disabled={busy || !!draft} onClick={() => onRun(id)}>
          <Play size={14} />
          只运行此步
        </button>
      </div>
    </aside>
  )
}
