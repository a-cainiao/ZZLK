import { useState } from "react"
import { ArrowDown, ArrowUp, Check, Copy, Film, Play, Scissors, Trash2 } from "lucide-react"
import { audioLabels, call, deliveryLabel, type AssemblyDraft, type AssemblyItem, type AudioMode,
  type Delivery, type ImportCandidates, type Project } from "./client"
import { CandidateImport } from "./MaterialChoices"
import { ClipPlayer } from "./VideoTakes"
import { Rehearsal } from "./Rehearsal"
import "./assembly.css"

type Props = {
  project: Project
  initial?: AssemblyDraft
  disabled: boolean
  onImport: ImportCandidates
  accept: (draft: AssemblyDraft, delivery?: Delivery) => void
}

const seconds = (n: number) => +n.toFixed(3) + " 秒"
const decimal = (s: string) => /^\d{1,4}(\.\d{1,3})?$/.test(s) && +s <= 1800
const sequence = (draft: AssemblyDraft) => draft.request.items.map(row => ({
  ...row, offset: String(row.offset), duration: String(row.duration),
}))
type Row = ReturnType<typeof sequence>[number]

function ChooseFootage({project: p, disabled, onImport, initial, prepare}: Props & {
  prepare: (request: unknown) => void
}) {
  const clips = p.asset_clips ?? []
  const [skip, omit] = useState<string[]>(() => initial
    ? clips.filter(c => !initial.request.items.some(r => r.clip_id === c.clip_id)).map(c => c.clip_id!) : [])
  const [target, change] = useState("")
  const [position, focus] = useState(0)
  const clip = clips[position]
  const chosen = clips.filter(row => row.clip_id && !skip.includes(row.clip_id))
  const invalid = chosen.length > 60 || (!!target && (!decimal(target) || +target < chosen.length))
  if (p.run?.pending.length || p.outputs.storyboard) return <p className="pr-warning">
    已保留当前任务和镜头。请先处理待办，已有分镜可在素材画布批量匹配短片。
  </p>
  return <>
    <div className="as-steps">
      <b><Film size={16}/>从原片开始</b><span>05 分镜</span><span>08 片段</span><span>剪辑台</span>
    </div>
    <p>按导入顺序起草分镜，保留每段原片。可以先看剪辑效果，再决定是否保存。</p>
    {initial && <p className="pr-match-notice">重新选片将按新顺序重排。原来的入点、字幕和台词会重置。
      {initial.delivery && "保留交付要求 · " + deliveryLabel(initial.delivery)}</p>}
    <CandidateImport ratio={p.settings.ratio} disabled={disabled} onImport={onImport}/>
    {clip && <>
      <div className="pr-row">
        <b>已选 {chosen.length} / {clips.length} 段</b>
        <button className="vc-link" disabled={disabled} onClick={() => omit(chosen.length === clips.length
          ? clips.map(c => c.clip_id!) : [])}>{chosen.length === clips.length ? "取消全选" : "全部选中"}</button>
      </div>
      <div className="pr-matches">
        <div className="pr-match-list" aria-label="候选短片导入顺序">
          {clips.map((row, i) => <div key={row.clip_id} data-active={position === i}>
            <input type="checkbox" aria-label={"选择第 " + (i+1) + " 段短片"} checked={!skip.includes(row.clip_id!)}
              disabled={disabled} onChange={e => omit(e.target.checked
                ? skip.filter(id => id !== row.clip_id) : [...skip, row.clip_id!])}/>
            <button onClick={() => focus(i)} aria-pressed={i === position}>
              <strong>第 {i+1} 段 · {seconds(row.duration)}</strong>
              <span title={row.action}>{row.action}</span>
            </button>
          </div>)}
        </div>
        <div className="pr-panel">
          <ClipPlayer key={clip.video_url} project={p.id} url={clip.video_url} label="待选原片"/>
          <small>{clip.action} · {clip.size || clip.ratio} · {clip.mute ? "无原声" : "有原声"}</small>
        </div>
      </div>
      <div className="pr-row as-next">
        <label className="vs-field">粗剪总时长（秒）
          <input placeholder="留空使用原长" inputMode="decimal" value={target} onChange={e => change(e.target.value)}/>
        </label>
        <button className="vs-primary" disabled={disabled || invalid || !chosen.length} onClick={() => prepare({
          revision:p.revision, items:chosen.map(c => ({clip_id:c.clip_id})), ...(target && {seconds:+target}),
          audio_mode:initial?.request.audio_mode, instruction:initial?.request.instruction,
        })}><Scissors size={15}/>预览分镜草稿</button>
      </div>
      <small className={invalid ? "pr-warning" : ""}>每段至少 1 秒。超过 60 秒的区间会分镜，合计最多 60 镜、30 分钟。</small>
    </>}
  </>
}

function DraftEditor({project:p, draft, disabled, revise, accept, reset, position}: Props & {
  draft: AssemblyDraft; revise: (request:unknown, position:number) => void; reset: () => void; position: number
}) {
  const [items, set] = useState(() => sequence(draft))
  const [mode, sound] = useState(draft.request.audio_mode)
  const [watch, rehearse] = useState(false)
  const [index, pick] = useState(Math.min(position, items.length-1))
  const [target, change] = useState("")
  const current = items[index]
  const track = (row: Row) => draft.clips.find(c => c.asset_clip_id === row.clip_id)!
  const clip = track(current)
  const total = items.reduce((sum, row) => sum + (+row.duration || 0), 0)
  const follow = draft.delivery
  const intent = follow?.audio
  const dirty = !!target || mode !== draft.request.audio_mode || JSON.stringify(items) !== JSON.stringify(sequence(draft))
  const conflict = mode !== "narration" && items.some(row => row.narration.trim())
  const invalid = items.findIndex(row => !decimal(row.offset) || !decimal(row.duration) || +row.duration < 1 ||
    +row.duration + +row.offset > (track(row).source_duration || 0) + .0005)
  const badTotal = !!target && (!decimal(target) || +target < items.length || +target > total + .0005)
  const ready = !disabled && !dirty && !draft.issues.length
  const manifest: Delivery = {deliverable:"manifest", audio:"auto", resolution:"auto", require_review:false,
    require_voice_review:false, limits:{}, instruction:"按已保存的分镜和原片预览剪辑清单"}
  function edit(changes: Partial<Row>) {
    set(items.map((row, i) => index === i ? {...row, ...changes} : row))
  }
  function move(delta: number) {
    const next = items.slice()
    next.splice(index, 1)
    next.splice(index+delta, 0, current)
    pick(index+delta)
    set(next)
  }
  if (watch) {
    const ids = draft.shots.map(s => s.scene_index)
    const view = {...p, settings:draft.settings, outputs:{storyboard:draft.shots, video_generation:draft.clips},
      valid:{storyboard:ids,video_generation:ids},review:{...p.review,local_clips:ids}}
    return <Rehearsal project={view} cuts={draft.cuts} selected={[]} startSelected={false} mix={null}
      close={position => {pick(position); rehearse(false)}}/>
  }
  return <>
    <div className="pr-row as-heading">
      <b>{items.length} 镜 · 剪辑 {seconds(total)} · {audioLabels[mode]}</b>
      <button className="vs-secondary" disabled={disabled || dirty} onClick={() => rehearse(true)}>
        <Play size={14}/>预演时间线</button>
    </div>
    <div className="as-layout">
      <div className="pr-panel as-left">
        <div className="pr-match-list" aria-label="分镜草稿顺序">
          {items.map((item, i) => <div key={i} data-active={i === index}>
            <button onClick={() => pick(i)} aria-pressed={i === index}>
              <strong>第 {i+1} 镜 · {item.title || track(item).description}</strong>
              <span>{item.offset || "–"} → {seconds(+item.offset + +item.duration)}{item.transition === "fade" && " · 淡入淡出"}</span>
            </button>
            <small>{item.duration}s</small>
          </div>)}
        </div>
        <div className="pr-row as-sort">
          <button className="vs-secondary" disabled={!index} onClick={() => move(-1)}><ArrowUp size={14}/>上移</button>
          <button className="vs-secondary" disabled={index === items.length-1} onClick={() => move(1)}><ArrowDown size={14}/>下移</button>
          <button className="vs-secondary" disabled={items.length >= 60} onClick={() => {
            set([...items.slice(0,index+1),{...current},...items.slice(index+1)])
            pick(index+1)
          }}><Copy size={14}/>复用</button>
          <button className="vs-secondary" disabled={items.length === 1} onClick={() => {
            set(items.filter((_,i) => i !== index))
            pick(Math.min(index,items.length-2))
          }}><Trash2 size={14}/>移除</button>
        </div>
        <div className="pr-row">
          <label className="vs-field">粗剪总时长（秒）
            <input inputMode="decimal" value={target} placeholder={"当前 " + +total.toFixed(3)} onChange={e => change(e.target.value)}/>
          </label>
          <label className="vs-field">声音模式
            <select value={mode} disabled={!!intent && intent !== "auto"}
              onChange={e => sound(e.target.value as AudioMode)}>
              {Object.entries(audioLabels).map(([k, name]) => <option key={k} value={k}>{name}</option>)}
            </select>
          </label>
        </div>
        <small>每镜至少 1 秒。确认后使用原片建立 05 分镜、08 片段和剪辑决定。不会生成图片或视频。</small>
      </div>
      <div className="pr-panel as-current">
        <ClipPlayer key={clip.video_url} project={p.id} url={clip.video_url} label="草稿原片"
          ranges={invalid === index ? undefined : [[+current.offset, +current.offset + +current.duration]]}/>
        <small>第 {index + 1} 镜 · {clip.description} · 原长 {seconds(clip.source_duration || 0)}</small>
        <div className="pr-row">
          <label className="vs-field">入点（秒）
            <input inputMode="decimal" value={current.offset} onChange={e => edit({offset:e.target.value})}/>
          </label>
          <label className="vs-field">使用时长（秒）
            <input inputMode="decimal" value={current.duration} onChange={e => edit({duration:e.target.value})}/>
          </label>
          <label className="vs-field">转场
            <select value={current.transition} onChange={e => edit({transition:e.target.value as AssemblyItem["transition"]})}>
              <option value="cut">直切</option><option value="fade">淡入淡出</option>
            </select>
          </label>
        </div>
        <div className="pr-row">
          <label className="vs-field">镜头标题
            <input maxLength={140} value={current.title} onChange={e => edit({title:e.target.value})}/>
          </label>
          <label className="vs-field">字幕
            <input maxLength={1000} value={current.caption} placeholder={mode === "narration" ? "默认沿用旁白" : "可选"}
              onChange={e => edit({caption:e.target.value})}/>
          </label>
        </div>
        {(mode === "narration" || current.narration) && <label className="vs-field">本镜旁白
          <textarea rows={2} maxLength={1000} placeholder="不需要配音的镜头可留空" value={current.narration}
            onChange={e => edit({narration:e.target.value})}/>
        </label>}
      </div>
    </div>
    {dirty ? <div className="pr-match-notice" role="status">
      {invalid >= 0 ? "第 " + (invalid+1) + " 镜超出原片范围或时长无效，请填写至多三位小数。" :
        badTotal ? "总时长应在 " + items.length + " 秒至 " + seconds(Math.min(total,1800)) + " 之间。" :
        conflict ? "草稿仍有旁白。请改回旁白配音，或清空已填写的旁白。" :
        "已修改，请更新草稿后再预演或保存。"}
    </div> : <>
      <small>项目参数将从 {p.settings.scene_count} 镜、{seconds(p.settings.duration_seconds)}、{audioLabels[p.settings.audio_mode || "source"]}
        调整为 {items.length} 镜、{seconds(draft.settings.duration_seconds)}、{audioLabels[mode]}。
        {draft.duration !== draft.settings.duration_seconds && "分镜按整秒记录，交付以剪辑时长 " + seconds(draft.duration) + " 为准。"}</small>
      {[...draft.notes, ...draft.issues].map(note => <p key={note} className="pr-warning">{note}</p>)}
    </>}
    {follow && <small>下一步可预览{deliveryLabel(follow)}。确认建分镜后仍需核对执行范围。</small>}
    <div className="pr-row as-actions">
      <button className="vc-link" disabled={disabled} onClick={reset}>重新选片</button>
      {dirty ? <button className="vs-primary" disabled={disabled || invalid >= 0 || badTotal || conflict} onClick={() =>
        revise({...draft.request, items:items.map(row => ({...row,offset:+row.offset,duration:+row.duration})),
          seconds:target ? +target : undefined, audio_mode:mode},index)}>更新草稿</button> : <>
        <button className="vs-secondary" disabled={!ready} onClick={() => accept(draft)}>仅保存到剪辑台</button>
        <button className="vs-primary" disabled={!ready} onClick={() => accept(draft, follow || manifest)}>
          <Check size={15}/>{follow?.deliverable === "mp4" ? "建立并预览 MP4 交付" : "建立并预览剪辑清单"}
        </button>
      </>}
    </div>
  </>
}

export default function AssemblyDesk(props: Props) {
  const {initial, project:p, disabled} = props
  const [draft, show] = useState(initial)
  const [choosing, choose] = useState(!initial)
  const [round, refresh] = useState({version:0, position:0})
  const [loading, wait] = useState(false)
  const [error, fail] = useState("")
  async function prepare(request: unknown, position=0) {
    fail("")
    wait(true)
    try {
      const result = await call<AssemblyDraft>("/projects/" + p.id + "/asset-clips/assemble/preview", request)
      show({...result, delivery:draft?.delivery})
      choose(false)
      refresh(r => ({version:r.version+1,position}))
    } catch (e) {fail(e instanceof Error ? e.message : "无法预览分镜草稿")}
    finally {wait(false)}
  }
  const stale = draft && !choosing && draft.request.revision !== p.revision
  return <section className="pr-panel as-desk" aria-label="候选短片建分镜" inert={loading || disabled}>
    {stale ? <p className="pr-warning">项目版本已变化。请关闭草稿，重新打开剪辑台。</p> :
      draft && !choosing ? <DraftEditor key={round.version} {...props} position={round.position}
        draft={draft} revise={prepare} reset={() => {choose(true); fail("")}}/> :
        <ChooseFootage {...props} initial={draft} prepare={prepare}/>}
    {choosing && draft && draft.request.revision === p.revision &&
      <button className="vc-link" onClick={() => {choose(false); fail("")}}>返回上次预览的草稿</button>}
    {loading && <small role="status">正在检查原片和裁切区间…</small>}
    {error && <p className="vs-error" role="alert">{error}</p>}
  </section>
}
