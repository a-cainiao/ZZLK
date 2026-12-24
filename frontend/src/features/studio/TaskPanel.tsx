import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { ArrowRight, CheckCircle2, CircleAlert, FlaskConical, GitBranch, ListChecks, ShieldCheck, WalletCards } from "lucide-react"
import { audioLabels, call, referenceUrl, type Budgets, type DirectorTask, type ImportCandidates, type Limits, type Operation, type Plan, type Preview,
  type Project, type SuppliedInputs, type TaskRound, type UsageReport } from "./client"
import { CandidateImport } from "./MaterialChoices"
import { ModelCalls } from "./Debug"
import { money } from "./VideoControls"
import type { MediaSection } from "./ShotMedia"
import "./production.css"

type Label = (key: string) => string
const states: Record<string, string> = {
  running: "执行中", success: "通过", completed: "已完成", failed: "未完成", paused: "已暂停", waiting_input: "待补充",
  reconcile: "待核对", interrupted: "已中断", reserved: "已预占", sending: "提交中", submitted: "供应商已收单",
  stored: "待取回", unknown: "待核对", charged: "已核对计费", released: "已释放", done: "已保存",
  stale: "待更新", rejected: "已退回",
}
const resources: Record<string, string> = {local: "本地", export: "导出", text: "文案", speech: "语音", image: "图片", video: "视频"}
const units = {images: "图片 · 张", videos: "视频 · 段", video_fen: "视频 · 分", text_requests: "制作文本 · 次"}
const keys = Object.keys(units) as (keyof Limits)[]
const scopes: Record<string, string> = {session: "本会话", project: "本项目", goal: "本任务"}
const scope = (ids?: number[]) => ids?.length && ids[0] !== 0 ? "第 " + ids.join("、") + " 镜" : "全片"

function SuppliedMedia({ inputs }: { inputs?: SuppliedInputs }) {
  const clips = inputs?.video_generation ?? []
  const frames = inputs?.generate_ref_images?.filter(i => !clips.includes(i)) ?? []
  return <>
    {!!clips.length && <small>{scope(clips)}沿用已采用的片段，跳过这些镜头的素材绑定和参考帧制作。</small>}
    {!!frames.length && <small>{scope(frames)}沿用已采用的参考帧，跳过这些镜头的素材绑定。</small>}
  </>
}

export function TaskBadge({ task, open, armed }: {task: DirectorTask; open: () => void; armed?: boolean}) {
  return <button className="pr-badge" onClick={open} title={task.objective}>
    <span><GitBranch size={14} />{task.label} · {states[task.status] || task.status}<ArrowRight size={14} /></span>
    {armed && <span className="pr-armed"><ShieldCheck size={14}/>已开启一次自动交付</span>}
    <small>{task.detail}</small>
  </button>
}

export function DeliveryPermission({ project, label, disabled, confirm, back }: {
  project: Project; label: Label; disabled: boolean; confirm: () => void; back: () => void
}) {
  const proposal = project.auto_delivery
  if (!proposal) return <div className="pr-panel">
    <p>任务已变化，当前无法设置自动交付。</p>
    <button className="vs-secondary" onClick={back}>查看任务进度</button>
  </div>
  const mix = project.edit_decision?.mix
  const gates = [proposal.review && "逐镜人工审片通过", proposal.voice_review && "旁白试听定版"].filter(Boolean)
  return <div className="pr-panel">
    <section className="pr-preview pr-permission">
      <div className="pr-row">
        <b><ShieldCheck size={17} />{proposal.enabled ? "已开启一次自动交付" : "素材齐备后自动交付一版"}</b>
        <small>{proposal.enabled ? "授权 v" + proposal.granted_at : "当前项目 v" + project.revision}</small>
      </div>
      <strong>{proposal.resolution === "auto" ? "自动分辨率" : proposal.resolution} MP4{proposal.enhance && " · 画质增强"}
        {" · "}{mix ? "按剪辑台混音" : audioLabels[proposal.mode]} · {scope(proposal.shots)}</strong>
      {mix && <small>原声 {mix.source}% · 旁白 {mix.narration}% · 配乐 {mix.music}%{mix.duck && " · 旁白时压低配乐"}</small>}
      <p>{gates.length ? "导出前需" + gates.join("、") + "。" : "原片齐备并通过文件检查后即可导出。"}成片仍需你验收。</p>
      <small>仅按需运行{proposal.steps.map(k => k === "voiceover" ? "声音安排" : label(k)).join("、")}。不调用生成模型，不新增付费请求。</small>
    </section>
    <div>
      <b>何时开始</b>
      {!!project.director_task?.blockers.length && <p className="pr-armed">{project.director_task.blockers.join("。")}</p>}
      <p>导入原片、录音或配乐，采用片段、切换版本或确认审阅后，导演会复查缺口。补齐最后一项即在本机执行。只导入候选短片不会启动。</p>
    </div>
    <div>
      <b>何时停止</b>
      <p>可在启动前取消。退回、撤销验收、修改剪辑或其他项目编辑会取消授权。发生错误会保留已保存的素材，等待手动处理。</p>
    </div>
    <div className="pr-row">
      <button className="vs-secondary" disabled={disabled} onClick={back}>返回任务进度</button>
      <button className="vs-primary" disabled={disabled} onClick={confirm}>
        {proposal.enabled ? "确认取消自动交付" : "确认开启一次自动交付"}
      </button>
    </div>
  </div>
}

function BudgetRows({ data }: {data: Budgets}) {
  return <div className="pr-budgets">
    {Object.entries(data).map(([k, line]) => <div key={k}>
      <b>{scopes[k]}</b>
      {keys.map((metric) => {
        const limit = line.limits[metric], used = line.used[metric] ?? 0
        const value = (n: number) => metric === "video_fen" ? money(n) : n
        return <div key={metric} data-full={limit != null && used >= limit}>
          <small>{units[metric]}</small>
          <strong>{value(used)}{limit != null && " / " + value(limit)}</strong>
          {metric === "video_fen" && !!line.used.unpriced && <small>有 {line.used.unpriced} 笔待核价</small>}
        </div>
      })}
    </div>)}
  </div>
}

function roundName(attempt: TaskRound, n: number) {
  if (attempt.reason) return "局部修正"
  if (attempt.auto_delivery_revision != null) return "自动交付"
  if (attempt.pause_after) return "断点执行"
  if (attempt.held) return "分批继续"
  if (!Object.keys(attempt.scopes).length) return "等待输入"
  return n === 1 ? "初始计划" : "继续执行"
}

export function TaskRounds({ task, label, initial = 0, queue, inspectTrace, tryRound, disabled }: {
  task: DirectorTask; label: Label; initial?: number; queue?: UsageReport["queue"]; inspectTrace: (revision: number) => void
  tryRound: (number: number) => void; disabled: boolean
}) {
  const [filter, setRound] = useState(initial)
  const round = !initial && task.attempts.length === 1 ? 1 : filter
  const plan = task.attempts[round - 1]
  const rows = task.delegations.filter(d => !plan || d.round === round)
  const returned = rows.filter(d => d.revision && (d.status === "success" || d.status === "failed"))
  const calls = rows.flatMap(d => d.calls ?? [])
  const extra = plan ? [
    {name:"断点后", scopes:plan.after_pause}, {name:"留待继续", scopes:plan.held}, {name:"计划复用", scopes:plan.reused},
    {name:"等待输入", scopes:plan.deferred},
  ].filter(g => g.scopes && Object.keys(g.scopes).length) : []
  return <section className="pr-panel" aria-label="专业任务记录">
    <div className="pr-row">
      <b>专业任务 · {rows.length}</b>
      <small>{queue?.map(s => resources[s.resource] + (s.running ? "执行中" : "排队中")).join(" · ")}</small>
      {(task.attempts.length > 1 || initial > 0) && <select className="pr-round-picker" aria-label="筛选执行轮次"
        value={round} onChange={e => setRound(Number(e.target.value))}>
        <option value={0}>全部轮次</option>
        {task.attempts.map((a, i) => <option key={i} value={i + 1}>
          第 {i + 1} 轮 · {roundName(a, i + 1)} · v{a.revision}
        </option>)}
      </select>}
    </div>
    {plan && <div className="pr-preview pr-round" key={"plan-" + round}>
      <div className="pr-row">
        <b>第 {round} 轮 · {roundName(plan, round)}</b>
        <small>起点 v{plan.revision} · 计划 {Object.keys(plan.scopes).length} 步 · 记录到 {calls.length} 次文本调用</small>
      </div>
      {plan.reason && <p className="pr-warning">返工原因 · {plan.reason}</p>}
      {plan.auto_delivery_revision != null && <small>使用 v{plan.auto_delivery_revision} 确认的一次本地交付授权</small>}
      {plan.pause_after && <p>在「{label(plan.pause_after)}」后暂停</p>}
      {!!Object.keys(plan.scopes).length && <div className="pr-round-scopes">
        {Object.entries(plan.scopes).map(([key, ids]) => <span key={key}>{label(key)} · {scope(ids)}</span>)}
      </div>}
      {plan.blockers?.map(item => <small key={item}>当时缺口 · {item}</small>)}
      {extra.map(g => <details key={g.name}>
        <summary>{g.name} · {Object.keys(g.scopes!).length} 步</summary>
        <div className="pr-round-scopes">
          {Object.entries(g.scopes!).map(([key, ids]) => <span key={key}>{label(key)} · {scope(ids)}</span>)}
        </div>
      </details>)}
      {!!returned.length && <div className="pr-row">
        <button type="button" className="vs-secondary" disabled={disabled} onClick={() => tryRound(round)}>
          <FlaskConical size={15}/>离线复测本轮
        </button>
        <small>按当时的输入逐项检查 {returned.length} 条记录，不写回项目。</small>
      </div>}
    </div>}
    {!rows.length ? <small>还没有委派给专业工具的执行记录。</small> : <div className="pr-tasks" key={"logs-" + round}>
      {[...rows].reverse().map(row => {
        const finding = task.findings.find(f => f.node === row.node && f.revision === row.revision)
        const result = row.status === "success" && finding
          ? finding.resolved ? "已修正" : finding.action === "repair" ? "已安排修正" : "待处理"
          : states[row.status] || row.status
        return <details key={row.id}>
          <summary><span>R{row.round}</span><b>{row.role} · {label(row.node)}</b><span>{scope(row.scope)}</span>
            <small>{row.duration_ms != null ? row.duration_ms + " ms" : resources[row.resource]}</small>
            <span>{result}</span></summary>
          <p>{row.detail || "等待工具结果"}</p>
          {finding && <p className={finding.resolved ? "pr-solved" : "pr-warning"}>
            复核 · {scope(finding.scope)} · {finding.detail}{finding.resolved && " · 已于 v" + finding.resolved + " 复核"}
          </p>}
          <ModelCalls calls={row.calls} label={row.role} />
          <div className="pr-row">
            {row.revision && <button className="vs-secondary" onClick={() => inspectTrace(row.revision!)}>
              调试输入 v{row.input_revision} → v{row.revision}</button>}
            <small>工具 {row.node} · {resources[row.resource]}资源</small>
          </div>
        </details>
      })}
    </div>}
  </section>
}

export function GoalPreview({ preview, disabled, inspect, label, markDirty }: {
  preview: Preview; disabled: boolean; inspect: (plan: Plan) => void; label: Label; markDirty: (dirty: boolean) => void
}) {
  const { plan, goal } = preview
  const [limits, set] = useState<Limits>(plan.goal_limits || {})
  const dirty = keys.some(k => (limits[k] ?? null) !== (plan.goal_limits?.[k] ?? null))
  if (preview.retry_revision) return null
  if (!plan.nodes.length || plan.single_image_test || plan.source_assets?.length) return null
  const deliverable = plan.export_mode && plan.export_mode !== "mock" ? "mp4" :
    plan.nodes.includes("video_integration") ? "manifest" : "steps"
  return <section className="pr-preview">
    <div className="pr-row">
      <b><ListChecks size={16} />{goal ? "导演目标 · " + goal.label : "画布调试"}</b>
      {!plan.resume_id && !plan.message && <label><input type="checkbox" checked={!!goal} disabled={disabled}
        onChange={e => inspect({...plan, goal: e.target.checked ? {deliverable} : null})} /> 导演跟进验收</label>}
      {goal && <small>最多 {goal.max_replans} 轮局部修正</small>}
    </div>
    <SuppliedMedia inputs={preview.supplied} />
    {goal && <>
      <p>{goal.criteria.join(" · ")}</p>
      {!!goal.forbidden?.length && <small>禁用 {goal.forbidden.map(label).join("、")}</small>}
      {!!goal.manifest_gaps?.length && <p className="pr-warning">{scope(goal.manifest_gaps)}缺原片。清单保留这些位置和时长，跳过对应的片段质检，不可直接导出 MP4。</p>}
      {plan.nodes.includes("video_generation") && !plan.resume_id && <label>
        <input type="checkbox" checked={!!goal.require_frame_review} disabled={disabled}
          onChange={e => inspect({...plan, goal: {...plan.goal!, require_frame_review: e.target.checked}})} /> 先逐镜确认实际参考帧，再制作视频片段
      </label>}
      {goal.require_frame_review && !!goal.deferred.video_generation?.length &&
        <small>本轮不提交视频，也不预占视频额度。审阅后继续时重新核对范围，真实视频需再次核价确认。</small>}
      {goal.deliverable === "mp4" && !plan.resume_id && <label>
        <input type="checkbox" checked={!!goal.require_review} disabled={disabled}
          onChange={e => inspect({...plan, goal: {...plan.goal!, require_review: e.target.checked}})} /> 等待逐镜人工审片通过再导出
      </label>}
      {goal.deliverable === "mp4" && plan.export_mode === "narration" && !plan.resume_id && <label>
        <input type="checkbox" checked={!!goal.require_voice_review} disabled={disabled}
          onChange={e => inspect({...plan, goal: {...plan.goal!, require_voice_review: e.target.checked},
            local_speech: e.target.checked && plan.nodes.includes("voiceover")})} /> 先制作本地试听，等有台词的镜头确认定版再导出
      </label>}
      {goal.blockers.map(reason => <p className="pr-warning" key={reason}>{reason}</p>)}
      {!!goal.blockers.length && <small>先推进无依赖冲突的步骤，补齐后可继续。不会自动购买素材。</small>}
    </>}
    <details>
      <summary><WalletCards size={15} /> 任务累计限额{keys.some(k => plan.goal_limits?.[k] != null) && " · 已设置"}</summary>
      {preview.budgets && <BudgetRows data={preview.budgets} />}
      <p>含预占，按本次、任务、项目与会话中剩余额度最小值执行。空白不限额，0 禁用。生产文本按工具请求计，导演对话单独统计。</p>
      {!plan.resume_id && <div className="pr-grid">
        {keys.map(key => <label className="vs-field" key={key}>{units[key]}
          <input type="number" min={0} step={1} placeholder="不限" value={limits[key] ?? ""} disabled={disabled}
            onChange={e => {
              const next = {...limits, [key]: e.target.value === "" ? null : Number(e.target.value)}
              set(next)
              markDirty(keys.some(k => (next[k] ?? null) !== (plan.goal_limits?.[k] ?? null)))
            }} />
        </label>)}
      </div>}
      {dirty && <button className="vs-secondary" disabled={disabled}
        onClick={() => inspect({...plan, goal_limits: limits})}>应用限额并重新预览</button>}
    </details>
  </section>
}

function Receipt({ item, project, label, busy, submit, current }: {item: Operation; project:string; label: Label; busy: boolean; current: boolean
  submit: (id: string, body: object) => void}) {
  const [action, pick] = useState(""), [note, write] = useState(""), [actual, amount] = useState("")
  const [keepFirst, keep] = useState(false)
  const first = item.partial_first && referenceUrl(project, item.partial_first)
  const open = ["unknown", "submitted", "stored"].includes(item.status)
  const fee = item.kind === "video"
  const names: Record<string,string> = {
    asset_image:"素材基准图",asset_video:"独立短片",canvas_image:"自由画布 · 图片",canvas_video:"自由画布 · 视频",
  }
  const name = names[item.step] || label(item.step)
  return <details className="pr-receipt" open={open}>
    <summary>
      <span className={open ? "pr-warning" : ""}>{states[item.status] || item.status}</span>
      <b>{name}{item.scene > 0 && " · 第 " + item.scene + " 镜"}</b>
      {current && <span>本任务</span>}
      <span>{item.units}{fee ? " 段" : " 张"}</span>
      {fee && <span>{item.actual != null ? "回传 " + money(item.actual) : "预估 " + money(item.estimate ?? null)}</span>}
    </summary>
    <small>{new Date(item.created * 1000).toLocaleString()} · 操作 {item.id} · 已发送 {item.sent} · 已保存 {item.saved}</small>
    <small>请求摘要 {item.request_digest.slice(0, 20)} · 原任务号 {item.external_id || "未收到"}</small>
    {item.note && <p>{item.note}</p>}
    {(open || (fee && item.status === "done" && item.actual == null)) && <>
      <div className="pr-row">
        {["submitted", "stored"].includes(item.status) && <button className="vs-primary" disabled={busy}
          onClick={() => submit(item.id, { action: "recover" })}>取回原任务</button>}
        <button className="vs-secondary" disabled={busy} onClick={() => pick("charged")}>核对已计费</button>
        {open && !item.saved && <button className="vs-secondary" disabled={busy} onClick={() => pick("released")}>核对未计费</button>}
      </div>
      {open && <small>先核对供应商记录。取回只读取原任务，手动结算将结束该记录的恢复流程。</small>}
      {first && <div className="pr-partial">
        <a href={first} target="_blank" rel="noreferrer"><img src={first} alt={"第 " + item.scene + " 镜已取回的首帧"}/></a>
        <div>
          <b>已保存首帧，缺少尾帧</b>
          <p>核对计费后可沿用首帧。当前按已发送的 {item.sent} 张计入累计额度。补尾帧需要重新预览和确认。</p>
          {action === "charged" && <label><input type="checkbox" checked={keepFirst} disabled={busy}
            onChange={e => keep(e.target.checked)}/> 继续原任务时，该镜仅补尾帧</label>}
        </div>
      </div>}
      {action && <div className="pr-row">
        <label className="vs-field">核对依据<input value={note} maxLength={160} onChange={e => write(e.target.value)}
          placeholder="请勿粘贴密钥或链接" /></label>
        {action === "charged" && fee && <label className="vs-field">实际金额（分）
          <input value={actual} type="number" min={0} step={1} onChange={e => amount(e.target.value)} /></label>}
        <button className="vs-secondary" onClick={() => {pick(""); keep(false)}}>取消</button>
        <button className="vs-primary" disabled={busy || !note.trim() || (fee && action === "charged" && !actual)}
          onClick={() => submit(item.id, {action, note, ...(action === "charged" && fee ? {actual_fen: Number(actual)} : {}),
            ...(first && keepFirst && action === "charged" ? {keep_first:true} : {})})}>
          {action === "charged" ? first && keepFirst ? "确认已计费并沿用首帧" : "确认已计费" : "确认释放预占"}</button>
      </div>}
    </>}
  </details>
}

export function VoiceRetry({ voice, initial, disabled, markDirty, preview, upload }: {
  voice: NonNullable<Preview["retry_voice"]>; initial: string; disabled: boolean
  markDirty: (dirty: boolean) => void; preview: (line: string) => void; upload: () => void
}) {
  const [line, setLine] = useState(initial)
  function edit(value: string) {
    setLine(value)
    markDirty(value !== initial)
  }
  return <section className="pr-preview">
    <b>第 {voice.scene_index} 镜 · 修正旁白</b>
    {voice.required_seconds != null && <p>上次朗读需要 {voice.required_seconds} 秒，当前可用 {voice.available_seconds} 秒。
      按上次语速建议约 {voice.suggested_length} 字，实际以试听为准。</p>}
    <label className="vs-field">本镜旁白
      <textarea rows={3} maxLength={3000} value={line} disabled={disabled} onChange={e => edit(e.target.value)} />
    </label>
    <div className="pr-row">
      {voice.suggestion && <button className="vs-secondary" disabled={disabled || line === voice.suggestion}
        onClick={() => edit(voice.suggestion!)}>试用开头短句</button>}
      {line !== initial && <button className="vs-secondary" disabled={disabled} onClick={() => edit(initial)}>撤销输入</button>}
      {line !== initial && <button className="vs-primary" disabled={disabled || !line.trim()}
        onClick={() => preview(line.trim())}>预览台词修改</button>}
      <button className="vs-secondary" disabled={disabled || line !== voice.text} onClick={upload}>改用已有录音</button>
    </div>
    <small>预览不会改动分镜。开始执行后只更新这句旁白和试听，保留画面与已填写的字幕。导出旁白前需要确认定版。</small>
  </section>
}

export function RetryActions({ project, label, disabled, retry }: {
  project: Project; label: Label; disabled: boolean; retry: (source: number) => void
}) {
  if (!project.retry_targets?.length) return null
  return <div className="pr-row">
    {project.retry_targets.map(t => <button key={t.revision} disabled={disabled} className="vs-secondary"
      onClick={() => retry(t.revision)} title={"预览 v" + t.revision + " 的失败步骤，保留原任务"}>
      只重试{scope(t.scope)} · {label(t.node)}
    </button>)}
  </div>
}

export function TaskPanel({ project: p, label, disabled, execute, inspectTrace, tryRound, openShot, match, recheck, resume, retry, onImport, openEdit, checkFiles, checkPackage, autoDelivery }: {
  project: Project; label: Label; disabled: boolean; execute: (url: string, data: object) => void
  inspectTrace: (revision: number) => void; openShot: (i:number, section?:MediaSection) => void
  tryRound: (number: number) => void
  match: (target:"missing" | "issues") => void; recheck: (ids:number[]) => void; resume: () => void
  retry: (source: number) => void
  onImport: ImportCandidates
  openEdit: () => void
  checkFiles: () => void
  checkPackage: () => void
  autoDelivery: () => void
}) {
  const task = p.director_task
  const report = useQuery({queryKey: ["studio-usage", p.id, p.revision],
    queryFn: () => call<UsageReport>("/projects/" + p.id + "/usage"),
    refetchInterval: p.run?.status === "running" || p.artwork?.status === "running" ? 1500 : false, retry: false})
  const data = report.data
  const [tab, select] = useState(task && task.status !== "reconcile" ? "任务进度" : "费用核对")
  const pending = data?.operations.filter(op => ["stored","unknown","submitted"].includes(op.status)).length
  const delivery = Array.from(new Set(p.edit_decision?.cuts.map(c => c.scene_index) ?? p.valid.storyboard ?? []))
  const available = new Set(p.review.local_clips)
  const waiting = task?.deliverable === "mp4" && !!p.run?.pending.length && ["failed", "paused"].includes(p.run.status)
  const canResume = !!p.run?.pending.length && ["failed", "paused"].includes(p.run.status)
  const frameReview = task?.require_frame_review && p.run?.pending.includes("video_generation") &&
    ["failed", "paused"].includes(p.run.status)
  const frameIds = task?.checks.find(r => r.kind === "frame_review")?.missing ?? []
  const issues = waiting ? delivery.flatMap(i => {
    const verdict = p.outputs.video_generation?.find(r => r.scene_index === i)?.review?.verdict
    const failed = p.valid.quality_check?.includes(i) &&
      p.outputs.quality_check?.find(r => r.scene_index === i)?.file_status === "failed"
    const action = p.review.unavailable_clips?.includes(i) ? "检查文件" : !available.has(i) ? "补原片"
      : failed ? "检查文件" : verdict === "rejected" ? "处理退回"
      : task.require_review && (verdict !== "approved" || p.review.outdated_reviews?.includes(i)) ? "审片" : ""
    return action ? [{i, action}] : []
  }) : []
  const failedClips = issues.filter(({action,i}) => action === "检查文件" && available.has(i)).map(({i}) => i)
  return <div className="pr-panel">
    <div className="debug-options">{["任务进度", "费用核对", "验收记录"].map(t =>
      <button key={t} aria-pressed={tab === t} onClick={() => select(t)}>{t}{t === "费用核对" && !!pending && " · " + pending}</button>)}</div>
    {tab === "任务进度" && (task ? <>
      <section className="pr-preview">
        <div className="pr-row"><b>{task.label} · {states[task.status] || task.status}</b>
          <small>起点 v{task.start_revision} · {task.attempts.length} 轮计划 · 局部修正 {task.replans}/{task.max_replans}</small></div>
        <p>{task.objective}</p>
        <strong>{task.detail}</strong>
        {p.auto_delivery && <div className="pr-row pr-delivery" data-enabled={p.auto_delivery.enabled}>
          <b><ShieldCheck size={16}/>{p.auto_delivery.enabled ? "已开启一次自动交付" : "素材齐备后自动交付一版"}</b>
          <button className="vs-secondary" disabled={disabled} onClick={autoDelivery}>
            {p.auto_delivery.enabled ? "取消自动交付" : "核对自动交付范围"}
          </button>
        </div>}
        {task.attempts.filter(a => a.auto_delivery_revision != null).map(a =>
          <small key={a.run_id} className="pr-armed">自动交付记录 · 授权 v{a.auto_delivery_revision} · 输入 v{a.revision} ·
            {" "}{Object.keys(a.scopes).map(label).join("、")}</small>)}
        <SuppliedMedia inputs={p.run?.supplied} />
        <RetryActions project={p} label={label} disabled={disabled} retry={retry}/>
        {!!p.review.repetition?.items.length && <div className="pr-row">
          <span>相同原片区间重复使用了 {p.review.repetition.seconds} 秒。</span>
          <button className="vs-secondary" disabled={disabled} onClick={openEdit}>核对重复用片</button>
        </div>}
        {!!p.review.stale_references?.length && <div className="pr-row">
          <span className="pr-warning">{scope(p.review.stale_references)}已换片，剪辑仍引用旧版。</span>
          <button className="vs-secondary" disabled={disabled} onClick={openEdit}>核对剪辑引用</button>
        </div>}
        {waiting && task.export_mode === "narration" && !!p.review.voice_overruns?.length && <div className="pr-row">
          <span className="pr-warning">{scope(p.review.voice_overruns)}的定版旁白放不下。</span>
          <button className="vs-secondary" disabled={disabled} onClick={openEdit}>调整片段时长</button>
        </div>}
        {task.rework && <small>对话中说「按退回意见修改」，可预览指定镜号的新字幕、旁白文案或剪辑顺序。保存后再继续交付。</small>}
        <small>授权 {scope(task.scene_indexes)} · {task.allowed_nodes.map(label).join("、")}</small>
        <small>验收条件 · {task.criteria.join("、")}</small>
        {(canResume || !!p.review.unavailable_clips?.length || !!p.review.missing_speech?.length || !!p.review.music_issue) &&
          <div className="pr-row">
            <button className="vs-secondary" disabled={disabled} onClick={checkFiles}>检查工程文件</button>
            <small>原件遗失或变化时，可从备份补回并保留验收记录。</small>
          </div>}
        {!!task.forbidden?.length && <small>禁止 {task.forbidden.map(label).join("、")}</small>}
        {frameReview && <div className="pr-row">
          {frameIds.map(i => <button className="vs-secondary" key={i} disabled={disabled}
            onClick={() => openShot(i,"frames")}>第 {i} 镜 · 审参考帧</button>)}
        </div>}
        {canResume && !waiting && <div className="pr-row">
          <button className="vs-primary" disabled={disabled} onClick={resume}>预览剩余步骤</button>
        </div>}
        {!!task.manifest_gaps?.length && task.status === "completed" && <div className="pr-row">
          {task.manifest_gaps.map(i => <button className="vs-secondary" key={i} disabled={disabled}
            onClick={() => openShot(i, "video")}>第 {i} 镜 · 补原片</button>)}
        </div>}
        {waiting && <div className="pr-row">
          {!!failedClips.length && <button className="vs-secondary" disabled={disabled}
            onClick={() => recheck(failedClips)}>只复检异常文件 · {failedClips.length} 镜</button>}
          {issues.some(({i, action}) => action === "补原片" && p.review.clip_matches?.[i]?.length) &&
            <button className="vs-secondary" disabled={disabled} onClick={() => match("missing")}>批量匹配候选短片</button>}
          {issues.some(({i, action}) => ["检查文件", "处理退回"].includes(action) && p.review.clip_matches?.[i]?.length) &&
            <button className="vs-secondary" disabled={disabled} onClick={() => match("issues")}>为退回或异常镜头换片</button>}
          {issues.map(({i,action}) => <button className="vs-secondary" key={i} disabled={disabled}
            onClick={() => openShot(i, "video")}>第 {i} 镜 · {action}
            {!!p.review.clip_matches?.[i]?.length && action !== "审片" && " · 有候选"}</button>)}
          {(task.require_voice_review || (p.edit_decision?.mix ? !!p.edit_decision.mix.narration : task.export_mode === "narration")) &&
            p.review.narration_pending?.filter(i => task.require_voice_review ||
            p.outputs.voiceover?.some(v => v.scene_index === i && !!v.source)).map(i =>
            <button className="vs-secondary" key={"voice-" + i} disabled={disabled}
              onClick={() => openShot(i, "voice")}>第 {i} 镜 · 试听定版</button>)}
          {(p.review.music_issue || (p.settings.audio_mode === "music" && !p.settings.music_key)) &&
            <button className="vs-secondary" disabled={disabled} onClick={() => openShot(delivery[0] || 1, "music")}>
              {p.settings.music_key ? "重新导入配乐" : "导入配乐"}
            </button>}
          <button className="vs-primary" disabled={disabled} onClick={resume}>预览剩余步骤</button>
          {!!p.valid.storyboard?.length && issues.some(({action}) => action !== "审片") &&
            <CandidateImport ratio={p.settings.ratio} disabled={disabled} onImport={onImport}
              target={issues.some(({action}) => action === "补原片") ? "missing" : "issues"}/>}
        </div>}
        {["completed", "rejected"].includes(task.status) && task.deliverable !== "steps" && !!delivery.length &&
          <div className="pr-row"><button className="vs-secondary" disabled={disabled}
            onClick={() => openShot(task.scene_indexes[0] || delivery[0],
              task.deliverable === "mp4" ? "movie" : task.deliverable === "audition" ? "voice" : undefined)}>
            {task.deliverable === "mp4" ? "查看与验收成片" : task.deliverable === "audition" ? "试听与定版" : "查看镜头素材"}
          </button>
            {task.deliverable === "mp4" && <button className="vs-secondary" disabled={disabled}
              onClick={checkPackage}>检查成片交付包</button>}
          </div>}
        {!!task.checks.length && <div className="pr-flags">{task.checks.map(check =>
          <span key={check.label} data-pass={check.passed}
            title={check.missing?.length ? "待完成 · " + scope(check.missing) : undefined}>
            {check.passed ? <CheckCircle2 size={13}/> : <CircleAlert size={13}/>}{check.label}
            {!!check.missing?.length && check.scope && check.scope.length > 1 &&
              " " + (check.scope.length - check.missing.length) + "/" + check.scope.length}
          </span>)}</div>}
      </section>
      {task.findings.map((row, n) => <p className={row.resolved ? "pr-solved" : "pr-warning"} key={n}>
        v{row.revision} · {label(row.node)} · {scope(row.scope)} · {row.detail}
        {row.resolved ? " · 已于 v" + row.resolved + " 复核" : row.action === "repair" ? " · 已安排局部修正" : " · 等待处理"}</p>)}
      {!!task.local_runs?.length && <details className="pr-preview">
        <summary>插入的局部调试 · {task.local_runs.length} 次</summary>
        {[...task.local_runs].reverse().map(run => <div key={run.run_id}>
          <b>{run.nodes.map(label).join("、")} · {scope(run.scene_indexes)} · {states[run.status] || run.status}</b>
          <p>{run.detail}</p>
          <div className="pr-row">{run.traces.map(row => <button className="vc-link" key={row.revision}
            onClick={() => inspectTrace(row.revision)}>{label(row.node)} · v{row.revision}</button>)}</div>
        </div>)}
      </details>}
      <TaskRounds key={task.id} task={task} label={label} queue={data?.queue} inspectTrace={inspectTrace}
        tryRound={tryRound} disabled={disabled}/>
    </> : <p>导演对话会记录目标和专业分工。手动画布可以在执行预览中开启「导演跟进验收」。</p>)}
    {tab === "费用核对" && (data ? <>
      <div className="pr-row"><b>已用与预占</b><button className="vc-link" onClick={() => report.refetch()}>刷新账本</button></div>
      <BudgetRows data={data.budgets}/>
      <small>显示用量和已配置的累计上限。视频费用优先采用返回用量折算，最终以供应商账单为准。历史恢复不会清空额度。</small>
      <b>本项目媒体请求 · {data.operations.length}</b>
      {!data.operations.length && <p>暂无付费媒体请求。模拟流程与本地导出不消耗媒体额度。</p>}
      {data.operations.map(item => <Receipt key={item.id + item.status} item={item} project={p.id} label={label} busy={disabled}
        current={item.goal === p.run?.goal_id}
        submit={(id, data) => execute("/operations/" + id + "/reconcile", {revision: p.revision, ...data})}/>)}
    </> : <p>{report.error?.message || "正在读取账本…"}</p>)}
    {tab === "验收记录" && <>
      {!p.reviews?.length && <p>暂无人工意见。可在镜头素材中确认参考帧、片段、配音和成片。</p>}
      {[...(p.reviews || [])].reverse().map(r => <div className="pr-preview" key={r.revision}>
        <b>v{r.revision} · {label(r.target)} · {scope([r.scene_index])} · {{approved:"通过", rejected:"退回", clear:"撤销"}[r.verdict]}</b>
        {r.ranges && <small>原片 {r.ranges.map(([a, b]) => a + "–" + b + " 秒").join("、")}</small>}
        {r.note && <p>{r.note}</p>}{r.sha256 && <small>SHA-256 · {r.sha256}</small>}
      </div>)}
    </>}
  </div>
}
