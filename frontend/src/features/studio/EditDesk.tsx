import { useMemo, useState } from "react"
import { ArrowLeft, ArrowRight, Copy, Film, Music2, Play, Plus, RotateCcw, Scissors, Trash2, Volume2 } from "lucide-react"
import { call, deliveryLabel, type Cut, type Delivery, type EditProposal, type Mix, type Plan, type Project, type VideoTake } from "./client"
import { ClipPlayer } from "./VideoTakes"
import { Rehearsal } from "./Rehearsal"
import { voiceWindows } from "./voiceTiming"

type Props = {project: Project; disabled: boolean}

const baseCut = (r: VideoTake): Cut => ({scene_index:r.scene_index, version_id:r.version_id || "",
  clip_in:r.clip_in ?? 0, duration:r.duration, transition:"cut", muted:false})
const names = {source:"原声", narration:"旁白", music:"配乐"}
const tracks = ["source", "narration", "music"] as const
const equal = (a: Cut[], b: Cut[]) => a.length === b.length && a.every((cut,i) =>
  (Object.keys(cut) as Array<keyof Cut>).every(k => cut[k] === b[i][k]))
const seconds = (s:number) => Number(s.toFixed(3)) + "s"
const draftPosition = (draft?: EditProposal) => (draft?.relinks?.[0]?.position ??
  draft?.separation?.changes[0]?.position ??
  draft?.voice_fit?.changes.find(r => r.duration > r.previous)?.position ??
  draft?.mix_changes?.muted[0] ?? draft?.mix_changes?.unmuted[0] ?? 1) - 1

function VoiceFitChanges({fit, at, pick}: {
  fit: NonNullable<EditProposal["voice_fit"]>; at: number; pick: (index:number)=>void
}) {
  return <section className="pr-panel" aria-label="旁白与剪辑时长变化">
    <b>{fit.keep_duration ? "总时长不变 · " + seconds(fit.target) : "全片时长 " + seconds(fit.original) + " → " + seconds(fit.target)}
      {" · "}保留定版声音、原片入点和混音</b>
    <div className="pr-relinks pr-voice-diff">
      {fit.changes.map(r => <div key={r.position}>
        <button type="button" className="vc-link" aria-pressed={at === r.position - 1} onClick={() => pick(r.position - 1)}>
          第 {r.position} 段 · 镜 {r.scene_index}
        </button>
        <span>{r.duration > r.previous ? "容纳旁白" : "缩短无台词段"} · {r.previous}s → {r.duration}s</span>
      </div>)}
    </div>
    {!!fit.review_again.length && <small className="pr-warning">
      第 {fit.review_again.join("、")} 镜增加了未审画面。要求人工审片时，需重新确认这些镜头。
    </small>}
  </section>
}

function MixChanges({proposal, at, pick}: {proposal: EditProposal; at: number; pick: (index:number)=>void}) {
  if (!proposal.mix_changes) return null
  const {before, muted, unmuted} = proposal.mix_changes
  const after = proposal.mix ?? before
  const positions = [...muted, ...unmuted].sort((a,b) => a-b)
  return <div className="pr-panel" role="group" aria-label="混音变化">
    <b>仅调整声音 · 保留画面、裁切与转场</b>
    <div className="pr-row pr-mix-diff">
      {tracks.filter(k => before[k] !== after[k]).map(k =>
        <span key={k}>{names[k]} {before[k]}% → {after[k]}%</span>)}
      {before.duck !== after.duck && <span>{after.duck ? "开启" : "关闭"}旁白时压低配乐</span>}
    </div>
    {!!positions.length && <div className="pr-row pr-mix-jumps">
      {positions.map(n => <button type="button" className="vs-secondary" key={n}
        aria-pressed={at === n-1} onClick={() => pick(n-1)}>
        第 {n} 段 · 镜 {proposal.cuts[n-1].scene_index} · {muted.includes(n) ? "静音" : "恢复"}原声
      </button>)}
    </div>}
  </div>
}

export function EditDesk({project:p, disabled, update, importClips, preview, proposal: initial, onSaved, selection, rehearsal, resume}: Props & {
  update:(p:Project)=>void; importClips:()=>void; preview:(mode:NonNullable<Plan["export_mode"]>, next:Project, delivery?:Delivery)=>void
  proposal?: EditProposal; onSaved:()=>void; selection: number[]; rehearsal?: number[]
  resume?:(revision:number)=>void
}) {
  const videos = useMemo(() => (p.outputs.video_generation || []).filter(r => p.valid.video_generation?.includes(r.scene_index)
    && !!r.version_id), [p.outputs.video_generation,p.valid.video_generation])
  const base = p.edit_decision?.cuts || videos.map(baseCut)
  const mode = p.settings.audio_mode || (p.settings.voiceover ? "narration" : "source")
  const [proposal, setProposal] = useState(initial)
  const [watching, rehearse] = useState<"all" | "selection" | null>(rehearsal ? rehearsal.length ? "selection" : "all" : null)
  const [target, setTarget] = useState("")
  const [roughError, setRoughError] = useState("")
  const [keepDuration, setKeepDuration] = useState(false)
  const [cuts, set] = useState<Cut[]>(proposal?.cuts || base)
  const [at, pick] = useState(draftPosition(proposal))
  const [mix, change] = useState<Mix | null>(proposal?.mix ?? p.edit_decision?.mix ?? null)
  const [draftRevision, setDraftRevision] = useState(proposal?.revision ?? p.revision)
  const [pending, wait] = useState(false)
  const [error, fail] = useState("")
  const [notice, show] = useState("")
  const selected = cuts[at], clip = videos.find(r => r.scene_index === selected?.scene_index)
  const end = cuts.reduce((t,r) => t + r.duration, 0)
  const changed = !!proposal || !equal(cuts, base) || JSON.stringify(p.edit_decision?.mix || null) !== JSON.stringify(mix)
  const asProposed = proposal && equal(proposal.cuts, cuts) && JSON.stringify(mix) === JSON.stringify(proposal.mix)
  const canFollowEdit = resume && !proposal?.delivery && !proposal?.manifest && (proposal?.relinks ||
    (changed && p.director_task?.deliverable === "mp4" && p.run?.pending.includes("video_integration")))
  const subset = !p.edit_decision && videos.length > 0 && videos.length < p.settings.scene_count
  const stale = cuts.some(c => !videos.some(video => video.version_id === c.version_id && video.scene_index === c.scene_index))
  const path = "/projects/" + p.id
  const outdated = draftRevision !== p.revision
  const blocked = pending || disabled || outdated
  const sourceLength = clip?.source_duration ?? clip?.duration ?? 0
  const invalid = cuts.some(c => {
    const v = videos.find(row => row.version_id === c.version_id)
    return !v || c.duration < .2 || c.clip_in < 0 || c.duration + c.clip_in > (v.source_duration ?? v.duration) + .04
  })
  const output = mix ? (mix.narration ? "narration" : "source") : mode
  const conflict = !!(proposal?.delivery && mix && proposal.delivery.audio !== "auto" && proposal.delivery.audio !== output)
  const voices = new Map(p.outputs.voiceover?.filter(v => p.valid.voiceover?.includes(v.scene_index))
    .map(v => [v.scene_index, v]))
  const shots = new Map(p.outputs.storyboard?.filter(s => p.valid.storyboard?.includes(s.scene_index))
    .map(s => [s.scene_index, s]))
  const voice = selected && output === "narration" ? voices.get(selected.scene_index) : undefined
  const contentSeconds = voice?.review?.verdict === "approved" ? voice.review.content_seconds : undefined
  const previewDisabled = blocked || changed || invalid || !cuts.length || subset
  const draftWithGaps = !p.edit_decision && videos.length < p.settings.scene_count &&
    p.valid.storyboard?.length === p.settings.scene_count
  function revise(next:Cut[], active:number) {
    set(next)
    pick(Math.max(0, Math.min(active, next.length - 1)))
    show("")
    fail("")
  }
  function edit(changes:Partial<Cut>) {
    revise(cuts.map((r,n) => n === at ? {...r,...changes} : r), at)
  }
  function move(delta:number) {
    const next = cuts.slice(), n = at + delta
    ;[next[at], next[n]] = [next[n], next[at]]
    revise(next,n)
  }
  async function requestDraft(kind: "rough" | "relink" | "fit-voice" | "separate") {
    wait(true)
    fail("")
    setRoughError("")
    try {
      const route = kind === "rough" ? "/rough-cut" : "/edit-decision/" + kind
      const next = await call<EditProposal>(path + route, {
        revision:draftRevision, seconds:kind === "rough" ? Number(target) : undefined,
        keep_duration:kind === "fit-voice" ? keepDuration : undefined,
      })
      setProposal(next)
      change(next.mix)
      revise(next.cuts, draftPosition(next))
    } catch(e) {
      const message = e instanceof Error ? e.message : "无法生成剪辑草稿"
      if (kind === "rough") setRoughError(message)
      else fail(message)
    }
    finally {wait(false)}
  }
  function discardDraft() {
    setProposal(undefined)
    revise(base, 0)
    change(p.edit_decision?.mix ?? null)
    setTarget("")
    onSaved()
  }
  async function save(reset=false, follow=false) {
    wait(true)
    fail("")
    try {
      const next = await call<Project>(path + "/edit-decision", {revision:draftRevision, cuts:reset ? [] : cuts,
        mix:reset ? null : mix, instruction:reset ? undefined : proposal?.instruction},
        !reset && asProposed ? proposal?.relink_receipt ?? proposal?.voice_fit?.receipt ?? proposal?.separation?.receipt : undefined)
      if (reset) {revise(videos.map(baseCut), 0); change(null)}
      setDraftRevision(next.revision)
      update(next)
      setProposal(undefined)
      setTarget("")
      onSaved()
      const recheck = (p.valid.quality_check || []).filter(i => !next.valid.quality_check?.includes(i))
      show((reset ? "已恢复分镜顺序。" : "决定已保存。") + (recheck.length
        ? "第 " + recheck.join("、") + " 镜的原片区间已变更，预览交付时将重新检查。"
        : "可预览剪辑清单或本地导出计划。"))
      if (follow && resume && canFollowEdit) resume(next.revision)
      else if (follow) preview(proposal?.manifest ? "mock" : output, next, proposal?.delivery)
    } catch(e) { fail(e instanceof Error ? e.message : "无法保存剪辑") }
    finally {wait(false)}
  }
  async function addMusic(file:File) {
    wait(true)
    fail("")
    try {
      const body = new FormData()
      body.set("file", file)
      const next = await call<Project>(path + "/music?mixing=true&revision=" + p.revision, body)
      setDraftRevision(next.revision)
      update(next)
      if (mix) change({...mix, music:mix.music || 25})
    } catch(e) {fail(e instanceof Error ? e.message : "音乐导入失败")}
    finally {wait(false)}
  }
  if (watching && !outdated) {
    const explicit = !!p.edit_decision || changed
    return <Rehearsal project={p} cuts={explicit ? cuts : undefined} mix={mix}
      selected={rehearsal?.length ? rehearsal : selection} startSelected={watching === "selection"}
      close={(position, scene) => {
        pick(explicit ? position : Math.max(0, cuts.findIndex(c => c.scene_index === scene)))
        rehearse(null)
      }} />
  }
  const repeats = p.review.repetition
  return <div className="pr-panel">
    <header className="pr-row"><b><Film size={16}/> {cuts.length} 个片段 · {seconds(end)}</b>
      <small>分镜原长 {p.settings.duration_seconds} 秒 · 剪辑独立保存</small>
      <button className="vs-secondary" onClick={() => rehearse("all")} disabled={blocked || invalid && !stale}>
        <Play size={14}/>预演时间线</button>
      <button className="vs-secondary" onClick={importClips} disabled={blocked || changed}>镜头素材</button>
    </header>
    {!changed && !subset && !invalid && !!repeats?.items.length && <section className="pr-preview" aria-label="重复用片">
      <div className="pr-row">
        <b><Copy size={15}/> 重复用片 · {repeats.seconds} 秒</b>
        {!repeats.skipped.length && <button className="vs-secondary" disabled={blocked}
          onClick={() => requestDraft("separate")}>预览错开入点</button>}
      </div>
      <small>已核对 {repeats.checked}/{repeats.total} 段。同一原片的以下区间已用过。有意重复时可以保留。</small>
      <div className="pr-relinks pr-voice-diff">
        {repeats.items.map(r => <div key={r.position}>
          <button type="button" className="vc-link" aria-pressed={at === r.position - 1} onClick={() => pick(r.position - 1)}>
            第 {r.position} 段 · 镜 {r.scene_index} · {r.clip_in}–{r.end} 秒
          </button>
          <span>与第 {r.earlier.join("、")} 段重叠 {r.seconds} 秒</span>
        </div>)}
      </div>
      {!!repeats.skipped.length && <small>第 {repeats.skipped.join("、")} 段缺少可核对的原片，请先补齐。</small>}
    </section>}
    {!changed && !invalid && !!p.review.voice_overruns?.length && <section className="pr-preview">
      <b>第 {p.review.voice_overruns.join("、")} 镜定版旁白超出片段时长</b>
      <small>只从原入点延长放不下旁白的片段。选择保持总时长时，可缩短无台词段，并保留字幕阅读时间。</small>
      <div className="pr-row">
        <label><input type="checkbox" disabled={blocked} checked={keepDuration}
          onChange={e => {setKeepDuration(e.target.checked); fail("")}}/> 保持总时长</label>
        <button className="vs-secondary" disabled={blocked} onClick={() => requestDraft("fit-voice")}>
          <Volume2 size={15}/>按定版旁白调整剪辑</button>
      </div>
    </section>}
    {!changed && !subset && !invalid && !!cuts.length && <details className="pr-preview">
      <summary><Scissors size={15}/> 按目标时长粗剪</summary>
      <small>保留全部片段、顺序、入点和定版旁白。先查看剪辑草稿，不会生成或导出媒体。</small>
      <div className="pr-row">
        <label className="vs-field">目标时长（秒）
          <input type="number" min={.2} step={.001} max={end} value={target} disabled={blocked}
            placeholder={"当前 " + seconds(end)} onChange={e => {setTarget(e.target.value); setRoughError("")}}/>
        </label>
        <button className="vs-secondary" disabled={blocked || !target || Number(target) < .2}
          onClick={() => requestDraft("rough")}>预览粗剪草稿</button>
      </div>
      {roughError && <p role="alert" className="pr-warning">{roughError}</p>}
    </details>}
    {proposal && <section className="pr-preview">
      <div className="pr-row"><b>导演剪辑草稿 · 尚未保存</b>
        <button className="vc-link" disabled={blocked} onClick={discardDraft}>撤销草稿</button>
      </div>
      <p>{proposal.instruction}</p>
      {proposal.delivery && <small>保存后可预览{deliveryLabel(proposal.delivery)}。执行前仍需确认。</small>}
      {proposal.mix_changes && (asProposed ? <MixChanges proposal={proposal} at={at} pick={pick}/> :
        <small>已手动调整混音草稿。保存前请核对下方的声音和画面。</small>)}
      {proposal.voice_fit && (asProposed ? <VoiceFitChanges fit={proposal.voice_fit} at={at} pick={pick}/> :
        <small>已手动调整时长草稿。请按下方时间线核对每一段的旁白与画面。</small>)}
      {proposal.separation && (asProposed ? <>
        <b>错开 {proposal.separation.seconds} 秒重复用片 · 保留顺序、时长与定版旁白</b>
        <div className="pr-relinks pr-voice-diff" aria-label="原片入点变化">
          {proposal.separation.changes.map(r => <div key={r.position}>
            <button type="button" className="vc-link" aria-pressed={at === r.position-1} onClick={() => pick(r.position-1)}>
              第 {r.position} 段 · 镜 {r.scene_index}
            </button>
            <span>原入点 {r.previous_in} 秒 → 新范围 {r.clip_in}–{r.end} 秒</span>
          </div>)}
        </div>
        <small>原声随画面一起移动。请预演并核对新画面与台词是否匹配。</small>
        {!!proposal.separation.review_again.length && <small className="pr-warning">
          第 {proposal.separation.review_again.join("、")} 镜超出已审区间，需要重新审片。
        </small>}
      </> : <small>已手动修改入点草稿。保存后将按新时间线重新检查重复用片。</small>)}
      {proposal.relinks && (asProposed ? <>
        <b>同步 {proposal.relinks.length} 处引用 · 保留顺序、时长、转场和混音</b>
        <div className="pr-relinks">
          {proposal.relinks.map(r => <div key={r.position}>
            <button type="button" className="vc-link" aria-pressed={at === r.position-1} onClick={() => pick(r.position-1)}>
              第 {r.position} 段 · 镜 {r.scene_index} · V{r.previous_version} → V{r.version}
            </button>
            <span>原入点 {r.previous_in} 秒 → 新范围 {r.clip_in}–{r.end} 秒</span>
          </div>)}
        </div>
      </> : <small>已手动调整同步草稿。请按下方时间线核对最终裁切与混音。</small>)}
      {proposal.timing && asProposed && <div className="pr-panel">
        <b>建议时长 {seconds(proposal.timing.original)} → {seconds(proposal.timing.target)} · 最短 {seconds(proposal.timing.minimum)}</b>
        {!!proposal.timing.protected_voices.length && <small>已为第 {proposal.timing.protected_voices.join("、")} 镜留足定版旁白时长。</small>}
        {!!proposal.timing.reading_warnings.length && <p className="pr-warning">
          第 {proposal.timing.reading_warnings.join("、")} 镜字幕或旁白可能偏快，请核对节奏。原文已保留。
        </p>}
      </div>}
      <small>可在下方调整，保存后保留分镜与原片。{proposal.simulated && "包含模拟片段，仅能制作清单。"}</small>
    </section>}
    {outdated && <p role="alert" className="pr-warning">项目版本已变化。请关闭剪辑台并按最新版本重新预览。</p>}
    {stale && <section className="pr-preview">
      <p className="pr-warning">片段版本已变化。可逐段指定版本，或恢复分镜顺序。</p>
      {!changed && !!p.review.stale_references?.length && <div className="pr-row">
        <button className="vs-secondary" disabled={blocked} onClick={() => requestDraft("relink")}>预览同步剪辑引用</button>
        <small>第 {p.review.stale_references.join("、")} 镜按新入点平移原有裁切，确认保存后生效。</small>
      </div>}
    </section>}
    {draftWithGaps && <p className="pr-warning">预览剪辑清单会为缺片保留时长。{subset && "保存剪辑决定后，仅使用下方已选片段交付。"}不会自动补拍。</p>}
    <section className="pr-tracks">
      {cuts.length > 0 ? <div style={{minWidth:Math.max(520, cuts.length * 85)}}>
        <div className="pr-lane"><b>画面</b>
          {cuts.map((cut,n) => <button key={n} aria-pressed={n === at} onClick={() => pick(n)} style={{flex:cut.duration}}
            data-missing={!videos.some(v => v.version_id === cut.version_id)}>
            <strong>镜 {cut.scene_index}</strong><small>{seconds(cut.duration)} {cut.transition === "fade" && "淡入出"}</small>
          </button>)}
        </div>
        <div className="pr-lane" data-color="speech"><b>声音</b>{cuts.map((cut,n) => {
          const v = voices.get(cut.scene_index)
          const words = v?.text ?? shots.get(cut.scene_index)?.dialogue_or_voiceover
          const confirmed = v?.review?.verdict === "approved"
          const short = output === "narration" && confirmed && (v.review?.content_seconds || 0) > cut.duration
          return <button key={n} onClick={() => pick(n)} style={{flex:cut.duration}} data-missing={short}>
            {output === "narration" ? (short ? "旁白超长" : confirmed ? "定版 WAV V" + (v.version_number || 1)
              : words?.trim() === "" ? "无台词" : v?.source ? "待定版" : "旁白") :
              output === "source" && !cut.muted ? "原声" : "无原声"}</button>
        })}</div>
        {!!mix?.source && output === "narration" && <div className="pr-lane" data-color="source"><b>原声</b>
          {cuts.map((cut,n) => <button key={n} onClick={() => pick(n)} aria-pressed={at === n}
            data-muted={cut.muted}>{cut.muted ? "静音" : mix.source + "%"}</button>)}
        </div>}
        <div className="pr-lane" data-color="subtitle"><b>字幕</b>{cuts.map((cut,n) => {
          const shot = shots.get(cut.scene_index)
          const draft = shot?.caption || (p.settings.voiceover && shot?.dialogue_or_voiceover)
          const sub = p.valid.subtitles?.includes(cut.scene_index)
            ? p.outputs.subtitles?.find(s => s.scene_index === cut.scene_index)?.text : draft ? "待对齐 · " + draft : ""
          return <button key={n} onClick={() => pick(n)} title={sub} style={{flex:cut.duration}}>{sub || "—"}</button>
        })}</div>
        {p.settings.music_key && <div className="pr-lane" data-color="music"><b>配乐</b><span>{p.settings.music_name} · {mix?.music ?? (mode === "music" ? 100 : 0)}%</span></div>}
      </div> : <p>还没有可剪辑的片段。导入现有原片或采用素材画布中的短片即可开始。</p>}
    </section>
    {selected && <div className="pr-cut">
      <div className="pr-monitor">
        {clip?.video_url.startsWith("studio-clip://") ?
          <ClipPlayer key={clip.video_url} project={p.id} url={clip.video_url} label="剪辑原片" /> :
          <span>{clip ? "模拟片段 · 仅清单" : "缺少片段"}</span>}
      </div>
      <div className="pr-panel">
        <div className="pr-row">
          <b>片段 {at+1} · 起点 {seconds(cuts.slice(0,at).reduce((n,r) => n+r.duration,0))}</b>
          <button title="前移" className="vs-secondary" disabled={!at} onClick={() => move(-1)}><ArrowLeft size={15}/></button>
          <button title="后移" className="vs-secondary" disabled={at === cuts.length-1} onClick={() => move(1)}><ArrowRight size={15}/></button>
          <button title="复制引用" className="vs-secondary" disabled={cuts.length >= 60}
            onClick={() => revise([...cuts.slice(0,at+1),{...selected},...cuts.slice(at+1)],at+1)}><Copy size={15}/></button>
          <button title="移除引用" className="vs-secondary" disabled={cuts.length <= 1}
            onClick={() => revise(cuts.filter((_,n) => n !== at),at)}><Trash2 size={15}/></button>
        </div>
        <div className="pr-grid">
          <label className="vs-field">原片<select value={selected.version_id}
            onChange={e => edit(baseCut(videos.find(v => v.version_id === e.target.value)!))}>
            {!videos.some(v => v.version_id === selected.version_id) && <option value={selected.version_id} disabled>原版本已变化</option>}
            {videos.map(r => <option value={r.version_id} key={r.version_id}>第 {r.scene_index} 镜 V{r.version_number}</option>)}
          </select></label>
          <label className="vs-field">入点（秒）<input type="number" min={0} max={sourceLength} step={.1} value={selected.clip_in}
            onChange={e => edit({clip_in:+e.target.value})}/></label>
          <label className="vs-field">时长（秒）<input type="number" min={.2} max={sourceLength} step={.1} value={selected.duration}
            onChange={e => edit({duration:+e.target.value})}/></label>
          <label className="vs-field">转场<select value={selected.transition}
            onChange={e => edit({transition:e.target.value as Cut["transition"]})}><option value="cut">直切</option><option value="fade">淡入淡出</option></select></label>
        </div>
        <div className="pr-row">
          <label><input type="checkbox" checked={selected.muted} onChange={e => edit({muted:e.target.checked})}/> 静音本段原声</label>
          <small>原长 {seconds(sourceLength)} · 出点 {seconds(selected.clip_in + selected.duration)}</small>
        </div>
        {invalid && <p className="pr-warning">请核对片段版本和裁切范围，单段最短 0.2 秒。</p>}
        {contentSeconds != null && (!voiceWindows(cuts)[at](contentSeconds)
          ? <p className="pr-warning">第 {selected.scene_index} 镜定版旁白需 {Math.ceil(contentSeconds * 1000) / 1000} 秒，请延长片段或重新配音。不会截断台词。</p>
          : <small>定版旁白 V{voice?.version_number || 1} · {seconds(contentSeconds)}，从片段起点播放。裁短片段只省略末尾静音。</small>)}
      </div>
    </div>}
    {!!cuts.length && (mode === "narration" || mode === "source") &&
      <section className="pr-preview">
        <div className="pr-row">
          <b><Volume2 size={15}/> 音轨混合</b>
          <label><input type="checkbox" checked={!!mix}
            onChange={e => change(e.target.checked ? {source:mode === "source" ? 100 : 25, narration:mode === "narration" ? 100 : 0,
              music:p.settings.music_key ? 25 : 0, duck:true} : null)}/> 自定义音量</label>
          <label className="vs-secondary"><Plus size={14}/><Music2 size={13}/>{p.settings.music_key ? "替换配乐" : "导入配乐"}
            <input type="file" accept=".wav,.m4a,.mp3" className="sr-only" disabled={blocked}
              onChange={e => {const file=e.target.files?.[0]; e.target.value=""; if(file) addMusic(file)}}/></label>
        </div>
        {p.review.music_issue && p.settings.music_key && <small className="pr-warning">{p.review.music_issue}</small>}
        {mix ? <>
          <div className="pr-sliders">{tracks.map(k =>
            <label key={k} className="vs-field">{names[k]} · {mix[k]}%
              <input type="range" min={0} max={200} step={1} value={mix[k]}
                disabled={(k === "music" && !p.settings.music_key) || (k === "narration" && mode !== "narration")}
                onChange={e => change({...mix,[k]:+e.target.value})}/>
            </label>)}</div>
          <label><input type="checkbox" checked={mix.duck} disabled={!mix.narration || !mix.music}
            onChange={e => change({...mix,duck:e.target.checked})}/> 旁白出现时自动压低配乐</label>
        </> : <small>按项目声音模式输出。启用自定义后可混入原声、已确认的旁白与配乐。</small>}
      </section>}
    {error && <p className="vs-error" role="alert">{error}</p>}
    {conflict && <p className="pr-warning" role="alert">当前旁白音量与交付要求冲突。请核对混音，或只保存剪辑决定。</p>}
    {notice && !changed && <p role="status">{notice}</p>}
    <div className="vs-foot">
      <button className="vs-secondary" disabled={blocked || (!changed && !p.edit_decision)} onClick={() => save(true)}>
        <RotateCcw size={14}/> 恢复分镜顺序</button>
      <button className="vs-secondary" disabled={blocked || (!changed && !subset) || !cuts.length || invalid} onClick={() => save()}>保存剪辑决定</button>
      {canFollowEdit ? <button className="vs-primary" disabled={blocked || invalid || !cuts.length}
        onClick={() => save(false, true)}>保存并预览剩余步骤</button> :
        proposal?.manifest || proposal?.delivery ? <button className="vs-primary" disabled={blocked || invalid || conflict || !cuts.length}
        onClick={() => save(false, true)}>{proposal.manifest ? "保存并预览剪辑清单" : "保存并预览 MP4 交付"}</button> : <>
        <button className="vs-secondary" disabled={draftWithGaps ? blocked || changed || invalid : previewDisabled}
          onClick={() => preview("mock", p)}>预览剪辑清单</button>
        <button className="vs-primary" disabled={previewDisabled} onClick={() => preview(output, p)}>预览 MP4 交付</button>
      </>}
    </div>
  </div>
}
