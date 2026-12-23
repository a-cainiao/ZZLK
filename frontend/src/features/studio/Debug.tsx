import { useEffect, useRef, useState } from "react"
import { ArrowRight, CheckCircle2, CircleAlert, CircleMinus, CirclePlay, Download, FlaskConical } from "lucide-react"
import { call, textSteps, type ModelCall, type PlanTrial, type Preview, type Project, type Trace, type Trial } from "./client"
import "./debug.css"

type Label = (key: string) => string
const json = (value: unknown) => JSON.stringify(value, null, 2) ?? "无"
const fields: Record<string, string> = {
  settings: "项目参数",
  memory: "项目记忆",
  assets: "素材库",
  asset_clips: "素材短片",
  edit_decision: "多轨剪辑",
  selections: "选材方案",
  reviews: "人工验收",
  locks: "镜头锁定",
  valid: "有效镜头",
}

export function ModelCalls({ calls, label }: { calls?: ModelCall[]; label: string }) {
  if (!calls?.length) return null
  const total = calls.every((r) => r.total_tokens != null)
    ? calls.reduce((n, r) => n + (r.total_tokens || 0), 0)
    : undefined
  return (
    <details className="vs-model-calls">
      <summary>
        {label} · {calls.length} 次文本调用{total != null && " · " + total + " tokens"}
      </summary>
      {calls.map((r, i) => (
        <div key={i}>
          {r.purpose} · {r.elapsed_ms} ms
          {r.failed && " · 请求失败"}
          {r.input_tokens != null && " · 输入 " + r.input_tokens}
          {r.output_tokens != null && " · 输出 " + r.output_tokens}
          {r.total_tokens == null && " · 未返回总用量"}
        </div>
      ))}
      <small>用量由供应商返回，实际费用请以供应商账单为准。</small>
    </details>
  )
}

function Changes({
  before,
  after,
  left,
  right,
}: {
  before: unknown
  after: unknown
  left: string
  right: string
}) {
  return (
    <div className="debug-diff">
      {[
        [left, json(before)],
        [right, json(after)],
      ].map(([title, value]) => (
        <div key={title}>
          <strong>{title}</strong>
          <pre>{value === "null" ? "暂无产物" : value}</pre>
        </div>
      ))}
    </div>
  )
}

const trialStatus = {success:"通过", failed:"失败", blocked:"等待上游"}
const comparisonLabel = {
  same: "产物一致", changed: "产物有变化", records: "仅对照记录", failed: "原执行失败", unavailable: "复测未通过",
}
const scopeName = (ids: number[]) => ids[0] === 0 ? "全片" : "第 " + ids.join("、") + " 镜"

export function TrialUpstream({ preview, label, disabled, onFill }: {
  preview: Preview; label: Label; disabled: boolean; onFill: () => void
}) {
  const added = Object.entries(preview.trial_additions ?? {})
  if (!preview.trial_can_fill || !added.length) {
    return preview.trial_reason ? <p className="vs-trial-reason">{preview.trial_reason}</p> : null
  }
  const count = preview.plan.settings.scene_count
  return <section className="vs-trial-fill" aria-label="离线补齐范围">
    <div className="pr-row">
      <b>仅在副本中补齐 {added.length} 步</b>
      <button type="button" className="vs-secondary" disabled={disabled} onClick={onFill}>
        <FlaskConical size={15}/>补齐上游试跑
      </button>
    </div>
    <p>{added.map(([key, ids]) => label(key) +
      (ids[0] === 0 || ids.length === count ? "" : "（" + scopeName(ids) + "）")).join("、")}</p>
    <p>沿用已有输入，缺少的内容用本地模板和模拟记录补齐。原计划保持不变。</p>
  </section>
}

export function PlanTrialView({report, project, label, order, back, backLabel}: {
  report:PlanTrial; project:Project; label:Label; order:string[]; back:()=>void; backLabel:string
}) {
  const added = report.added ?? {}
  const history = report.historical
  const [position, pick] = useState(() => {
    const problem = report.steps.findIndex(r => r.status !== "success")
    if (problem >= 0) return problem
    if (history) return Math.max(0, report.steps.findIndex(r => r.reference &&
      (["failed","changed"].includes(r.reference.comparison) || r.reference.notes?.length)))
    return Math.max(0, report.steps.findIndex(r => !added[r.node]))
  })
  const navigation = useRef<HTMLElement>(null)
  useEffect(() => {
    const nav = navigation.current
    const step = nav?.querySelector<HTMLButtonElement>("button[aria-pressed=true]")
    if (!nav || !step) return
    const rect = step.getBoundingClientRect(), frame = nav.getBoundingClientRect()
    if (rect.bottom > frame.bottom || rect.top < frame.top) nav.scrollTop += rect.top - frame.top
    if (rect.right > frame.right || rect.left < frame.left) nav.scrollLeft += rect.left - frame.left
  }, [position])
  const [tab, choose] = useState(history ? "对比当时产物" : "试跑产物")
  const row = report.steps[position]
  const reference = row.reference
  const saved = project.outputs[row.node]
  const before = Array.isArray(saved) && row.scope[0] !== 0 ? saved.filter(s => row.scope.includes(s.scene_index)) : saved
  const canCompare = !history && report.revision === project.revision && row.output != null && saved != null
  const active = tab === "对比主项目" && !canCompare ? "试跑产物" : tab
  const count = report.steps.filter(r => r.status === "success").length
  const groups = [
    ["复用",report.reused], ["断点后",report.after_pause], ["本轮未选",report.held], ["等待输入",report.deferred],
    ["当时未返回",history?.omitted ?? {}],
  ] as const
  function download() {
    const file = new Blob([json(report)], {type:"application/json"})
    const link = document.createElement("a")
    link.href = URL.createObjectURL(file)
    link.download = "offline-trial-" + (history ? "round-" + history.round + "-" : "") + "v" + report.revision + ".json"
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  return <div className="vs-debug vs-trial">
    <div className="pr-row">
      <b>{history ? "第 " + history.round + " 轮 · " : "本轮 "}{count} / {report.steps.length}
        {history ? " 项复测通过" : " 步通过"}</b>
      <span>{history ? "轮次起点 v" + history.start_revision : "基于 v" + report.revision} · 项目和费用记录未改变</span>
    </div>
    {history && <p className="vs-trial-added">每项单独使用委派时的输入，复测产物不会传给下一步。{Object.keys(history.omitted).length > 0 &&
      "当时未返回的任务已跳过，可展开下方范围查看。"}</p>}
    <p>文字用本地模板，图片和视频用占位记录，质检只核对记录。未调用外部模型、制作试听或导出 MP4。</p>
    {!!Object.keys(added).length && <p className="vs-trial-added">临时补齐 {Object.keys(added).length} 步 · {Object.keys(added).map(label).join("、")}</p>}
    {!!report.run_errors?.length && <details className="vs-trial-rest pr-warning" open>
      <summary>正式执行仍受限 · {report.run_errors.length} 项待处理</summary>
      {report.run_errors.map((reason,i) => <p key={i}>{reason}</p>)}
    </details>}
    {report.blockers.map(reason => <span className="pr-warning" key={reason}>{history && "当时缺口 · "}{reason}</span>)}
    {groups.some(([,items]) => Object.keys(items).length > 0) && <details className="vs-trial-rest">
      <summary>查看复用与未试跑范围</summary>
      {groups.map(([group,items]) => Object.keys(items).length > 0 && <p key={group}>
        <b>{group}</b> {Object.entries(items).map(([k,ids]) => label(k) + "（" + scopeName(ids) + "）").join("、")}
      </p>)}
    </details>}
    <div className="vs-trial-split">
      <nav ref={navigation} aria-label="试跑步骤">
        {report.steps.map((r,i) => {
          const Icon = r.status === "success" ? CheckCircle2 : r.status === "failed" ? CircleAlert : CircleMinus
          const repeat = history && report.steps.some(other => other !== r && other.node === r.node)
          return <button key={r.reference?.revision ?? r.node} className="vs-trial-step" data-status={r.status}
            aria-pressed={i === position} onClick={() => pick(i)}>
            <span>{String(order.indexOf(r.node)+1).padStart(2,"0")}</span>
            {label(r.node)}
            {repeat && <small>{scopeName(r.scope)}</small>}
            {r.reference && (r.reference.notes?.length || ["failed","changed"].includes(r.reference.comparison)) &&
              <small className="vs-trial-alert">{r.reference.notes?.length ? "注意" : r.reference.comparison === "failed" ? "原失败" : "变化"}</small>}
            {added[r.node] && <small>补齐</small>}
            <Icon aria-label={trialStatus[r.status]} size={15}/>
          </button>
        })}
      </nav>
      <article>
        <div className="pr-row">
          <b>{label(row.node)} · {row.agent}{added[row.node] && " · 临时补齐"}</b>
          <small>{scopeName(row.scope)}{row.duration_ms != null && " · " + row.duration_ms + " ms"}</small>
        </div>
        {reference && <div className="vs-trial-reference" data-result={reference.comparison}>
          <div className="pr-row">
            <b>{comparisonLabel[reference.comparison]}</b>
            <span>原输入 v{reference.input_revision} → 返回 v{reference.revision}</span>
          </div>
          <p>当时 · {reference.detail}</p>
          {reference.notes?.map(note => <p className="pr-warning" key={note}>{note}</p>)}
        </div>}
        <p className={row.status !== "success" ? "pr-warning" : ""}>{history && "复测 · "}{row.detail}</p>
        <div className="debug-options">
          {[...(reference ? ["对比当时产物"] : []), "试跑产物", "步骤输入", "项目参数", ...(canCompare ? ["对比主项目"] : [])].map(t =>
            <button key={t} aria-pressed={active === t} onClick={() => choose(t)}>{t}</button>)}
        </div>
        {active === "对比当时产物" && reference ? <Changes key={reference.revision} before={reference.output}
          after={row.output ?? null} left={"当时产物 v" + reference.revision} right="本次复测"/> :
        active === "对比主项目" ? <Changes key={row.node} before={before} after={row.output}
          left={"主项目 v" + project.revision} right="本轮试跑"/> :
        <pre key={position + active}>{active === "项目参数" ? json({settings:report.settings, instruction:report.instruction}) :
          row.status === "blocked" ? "上游尚未通过，未使用旧产物。" :
          active === "步骤输入" ? json(row.inputs) : row.output == null ? "此步没有返回产物。" :
            typeof row.output === "string" ? row.output : json(row.output)}</pre>}
      </article>
    </div>
    <div className="vs-foot">
      <button className="vs-secondary" onClick={download}><Download size={15}/>下载试跑记录</button>
      <button className="vs-primary" onClick={back}>返回{backLabel}</button>
    </div>
  </div>
}

export function Compare({
  source,
  project,
  label,
  back,
}: {
  source: Project
  project: Project
  label: Label
  back: () => void
}) {
  const parts = (p: Project): Record<string, unknown> => ({
    settings: p.settings,
    memory: p.memory,
    assets: p.assets,
    asset_clips: p.asset_clips,
    edit_decision: p.edit_decision,
    selections: p.selections,
    reviews: p.reviews,
    locks: p.locks,
    valid: p.valid,
    ...p.outputs,
  })
  const old = parts(source)
  const now = parts(project)
  const changed = [...new Set([...Object.keys(old), ...Object.keys(now)])].filter(
    (k) => json(old[k]) !== json(now[k])
  )
  const [key, select] = useState(changed[0])
  const selected = changed.includes(key) ? key : changed[0]
  return (
    <div className="vs-debug">
      <div className="vs-foot">
        <button className="vs-secondary" onClick={back}>
          返回版本历史
        </button>
        <span>
          v{source.revision} 与当前版本 v{project.revision} · {changed.length} 项变化
        </span>
      </div>
      {selected ? (
        <>
          <div className="debug-options">
            {changed.map((k) => (
              <button key={k} aria-pressed={selected === k} onClick={() => select(k)}>
                {fields[k] || label(k)}
              </button>
            ))}
          </div>
          <Changes
            before={old[selected]}
            after={now[selected]}
            left={"历史版本 v" + source.revision}
            right={"当前版本 v" + project.revision}
          />
        </>
      ) : (
        <p>这两个版本的参数、素材和步骤产物一致。</p>
      )}
    </div>
  )
}

export function StepTrace({
  data,
  label,
  retry,
  disabled,
  project,
  update,
}: {
  data: Trace
  label: Label
  retry: () => void
  disabled: boolean
  project: Project
  update: (p: Project) => void
}) {
  const [tab, choose] = useState("产物变化")
  const [trial, setTrial] = useState<Trial>()
  const [error, fail] = useState("")
  const [busy, wait] = useState(false)
  const { entry } = data
  async function experiment(adopt: boolean) {
    const path = "/projects/" + project.id
    wait(true)
    fail("")
    try {
      if (adopt && trial) update(await call<Project>(path + "/trials/" + trial.id + "/adopt", { revision: trial.revision }))
      else {
        setTrial(await call<Trial>(path + "/trace/" + entry.revision + "/trial", { revision: project.revision }))
        choose("隔离试验")
      }
    } catch (e) { fail(e instanceof Error ? e.message : "试验未完成") }
    finally { wait(false) }
  }
  return (
    <div className="vs-debug">
      <div className="vs-summary">
        <strong>
          {label(entry.node)} · v{entry.revision}
        </strong>
        <span>
          {entry.model || (textSteps.includes(entry.node)
            ? data.use_llm ? "文本模型已启用" : "本地样稿 · 未调用文本模型"
            : "本地执行")} · {entry.duration_ms} ms
        </span>
      </div>
      <p className={entry.status === "failed" ? "vs-error" : "vs-reply"}>{entry.detail}</p>
      <ModelCalls calls={entry.calls} label="本步骤" />
      <div className="debug-options">
        {["产物变化", "调用输入", "项目参数", ...(entry.provenance ? ["依赖校验"] : []), ...(trial ? ["隔离试验"] : [])].map((t) => (
          <button key={t} aria-pressed={tab === t} onClick={() => choose(t)}>
            {t}
          </button>
        ))}
      </div>
      {tab === "隔离试验" && trial ? <>
        <p>沿用 v{trial.input_revision} 的输入与临时指令 · 离线模拟 · {trial.duration_ms} ms</p>
        {[...trial.notes, ...trial.blockers].map(note => <p key={note} className="pr-warning">{note}</p>)}
        <Changes before={data.after} after={trial.output} left="当时的返回" right="隔离试验结果" />
        {!trial.blockers.length && <button className="vs-secondary" disabled={disabled || busy || project.revision !== trial.revision}
          onClick={() => experiment(true)}>采用到当前项目并更新下游状态</button>}
      </> : tab === "依赖校验" ? <pre>{json(entry.provenance)}</pre> : tab === "产物变化" ? (
        <Changes before={data.before} after={data.after} left="执行前" right="本次返回" />
      ) : (
        <pre>
          {json(tab === "调用输入" ? { instruction: data.instruction, source_assets: data.source_assets, ...data.inputs } : data.settings)}
        </pre>
      )}
      {error && <p className="vs-error" role="alert">{error}</p>}
      <div className="vs-foot">
        <a
          href={"data:application/json;charset=utf-8," + encodeURIComponent(json(data))}
          download={entry.node + "-v" + entry.revision + ".json"}
        >
          <Download size={15} />
          导出调试记录
        </a>
        <button className="vs-secondary" disabled={disabled || busy} onClick={() => experiment(false)}>以当时输入试验</button>
        <button className="vs-primary" disabled={disabled || busy} onClick={retry}>
          <CirclePlay size={15} />
          用当前输入重跑此步
        </button>
      </div>
    </div>
  )
}

export function PreviewImpact({ preview, label }: { preview: Preview; label: Label }) {
  const list = (items: Record<string, number[]>) =>
    Object.entries(items)
      .map(([key, ids]) => label(key) + (ids[0] === 0 ? "" : "（" + ids.join("、") + " 镜）"))
      .join("、")
  const changes = list(preview.replaced)
  const stale = list(preview.invalidated)
  if (!changes && !stale) return null
  return (
    <details className="vs-impact" open={!!stale}>
      <summary>
        <ArrowRight size={14} /> 执行影响 · 将替换 {Object.keys(preview.replaced).length} 步，
        {Object.keys(preview.invalidated).length} 步需更新
      </summary>
      {changes && <p>重跑并替换　{changes}</p>}
      {stale && <p>需要重新运行　{stale}</p>}
      <small>旧版本仍可在历史中查看和恢复。</small>
    </details>
  )
}
