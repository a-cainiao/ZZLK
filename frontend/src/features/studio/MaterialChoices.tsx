import { useRef, useState } from "react"
import { Bookmark, FolderOpen, Scissors } from "lucide-react"
import { call, deliveryLabel, type Adoption, type ClipMatchRequest, type ClipMatches, type ImportCandidates, type Project, type SavedSelection } from "./client"
import { ClipPlayer } from "./VideoTakes"

type Shared = {project: Project; disabled: boolean; update: (p: Project) => void}

export function CandidateImport({disabled, onImport, ids, target, ratio}: {
  disabled: boolean; onImport: ImportCandidates; ids?: string[]; target?: "missing" | "issues"; ratio: string
}) {
  const input = useRef<HTMLInputElement>(null)
  const [linked, setLinked] = useState(false)
  return <section className="pr-import" aria-label="本地候选短片">
    <div className="pr-row">
      <button type="button" className="vs-secondary" disabled={disabled} onClick={() => input.current?.click()}>
        <FolderOpen size={15}/>{target ? "导入并匹配本地短片" : "批量导入候选短片"}
      </button>
      <input ref={input} hidden aria-label="选择本地候选短片" type="file" multiple accept=".mp4,.mov,.mkv,.webm"
        disabled={disabled} onChange={e => {
          const files = Array.from(e.target.files ?? [])
          e.target.value = ""
          if (files.length) onImport(files, linked && ids ? ids : [], target)
        }}/>
      {!!ids?.length && <label><input type="checkbox" checked={linked} disabled={disabled}
        onChange={e => setLinked(e.target.checked)}/> 标记每段都使用了当前连线的 {ids.length} 项素材</label>}
    </div>
    <small>选择 {ratio} 视频，每段最多 256 MiB。只加入候选，确认采用后才会修改镜头。</small>
  </section>
}

function candidateRanges(item: Adoption, sync = true): [number, number][] {
  return sync && item.edit_changes?.length
    ? item.edit_changes.map(c => [c.clip_in, c.end])
    : [[item.offset, item.end]]
}

function ShotChoice({ project, batch, scene, disabled, close, accept, checked }: {
  project: Project; batch: ClipMatchRequest; scene: number; disabled: boolean
  checked: ClipMatches["items"]
  close: () => void; accept: (next: ClipMatches) => void
}) {
  const override = batch.overrides.find(o => o.scene_index === scene)
  const [clip, choose] = useState(override?.clip_id ?? "")
  const [offset, trim] = useState(String(override?.offset ?? batch.offset))
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  const valid = /^\d+(?:\.\d{1,3})?$/.test(offset) && Number(offset) <= 1800
  const other = batch.overrides.filter(o => o.scene_index !== scene)
  const available = project.asset_clips?.filter(c => c.clip_id && c.ratio === project.settings.ratio) ?? []
  const shot = project.outputs.storyboard?.find(s => s.scene_index === scene)
  const candidate = available.find(c => c.clip_id === clip)
  async function rematch() {
    if (disabled || busy || !valid) return
    const overrides = [...other]
    if (clip || Number(offset) !== batch.offset) {
      overrides.push({scene_index: scene, offset: Number(offset), clip_id: clip || null})
    }
    wait(true)
    fail("")
    try {
      const preferred = checked.filter(r => r.scene_index !== scene).map(({scene_index, clip_id}) => ({scene_index, clip_id}))
      const next = await call<ClipMatches>("/projects/" + project.id + "/asset-clips/match", {...batch, overrides, preferred})
      if (next.revision !== batch.revision || next.target !== batch.target ||
          next.items.some(item => !batch.scene_indexes.includes(item.scene_index))) {
        throw new Error("匹配范围或版本已变化，请重新选择镜头。")
      }
      accept(next)
    } catch (e) {
      fail(e instanceof Error ? e.message : "重新匹配失败")
    } finally {
      wait(false)
    }
  }
  return <form className="pr-preview pr-shot-choice" aria-label="逐镜调整候选短片"
    onSubmit={e => {e.preventDefault(); void rematch()}}>
    <b>调整第 {scene} 镜 · {shot?.title} · 需要 {shot?.duration} 秒</b>
    <div className="pr-choice-fields">
      <label className="vs-field">本镜短片
        <select value={clip} disabled={disabled || busy} onChange={e => {choose(e.target.value); fail("")}}>
          <option value="">导演自动匹配</option>
          {available.map((c, n) => {
            const used = other.find(o => o.clip_id === c.clip_id)
            return <option key={c.clip_id} value={c.clip_id} disabled={!!used}>
              {n+1}. {c.action} · {+c.duration.toFixed(3)} 秒{used && " · 第 " + used.scene_index + " 镜已指定"}
            </option>
          })}
        </select>
      </label>
      <label className="vs-field">本镜入点（秒）
        <input type="number" value={offset} min={0} max={1800} step={.001} required
          disabled={disabled || busy} onChange={e => {trim(e.target.value); fail("")}}/>
      </label>
    </div>
    {candidate && valid && shot && <small>指定「{candidate.action}」，从 {+offset} 秒取到 {+(+offset + shot.duration).toFixed(3)} 秒。</small>}
    {!valid && <small className="pr-warning">入点需在 0 至 1800 秒之间，最多三位小数。</small>}
    <small>指定的短片只分给这一镜。导演会重新分配其他短片，画面或裁切有变化的镜头需重新勾选。重新匹配不会保存或导出。</small>
    {error && <p className="vs-error" role="alert">{error}</p>}
    <div className="pr-row">
      <button type="button" className="vs-secondary" disabled={busy} onClick={close}>取消调整</button>
      <button type="submit" className="vs-primary" disabled={disabled || busy || !valid}>{busy ? "正在核对…" : "重新匹配本批"}</button>
    </div>
  </form>
}

export function MatchPreview({project: p, matches, disabled, apply, update}: {
  project: Project; matches: ClipMatches; disabled: boolean; apply: (items: ClipMatches["items"], resume: boolean) => void
  update: (batch: ClipMatches) => void
}) {
  const [selected, set] = useState<number[]>([])
  const [index, focus] = useState(0)
  const [editing, edit] = useState<number>()
  const [notice, show] = useState("")
  const current = matches.items[index]
  const repair = !!matches.target && matches.target !== "missing"
  const stale = matches.revision !== p.revision
  const chosen = matches.items.filter(r => selected.includes(r.scene_index))
  const canResume = p.director_task?.deliverable === "mp4" && p.run?.status === "paused" && p.run.pending.length > 0
  const follow = matches.delivery
  const automatic = p.auto_delivery?.enabled
  const ready = !disabled && !stale && chosen.length > 0 && !editing
  const shot = p.outputs.storyboard?.find(s => s.scene_index === current?.scene_index)
  function accept(next: ClipMatches) {
    const prior = new Map(matches.items.map(r => [r.scene_index, r.receipt]))
    const kept = next.items.filter(r => selected.includes(r.scene_index) && prior.get(r.scene_index) === r.receipt)
    const removed = selected.filter(i => !kept.some(r => r.scene_index === i)).sort((a,b) => a-b)
    show(removed.length ? "第 " + removed.join("、") + " 镜的匹配结果有变化，已取消勾选。请重新核对。" :
      "已重新匹配，原有勾选未变。项目尚未修改。")
    set(kept.map(r => r.scene_index))
    focus(Math.max(0, next.items.findIndex(r => r.scene_index === editing)))
    edit(undefined)
    update({...next, delivery: follow})
  }
  return <div className="pr-panel">
    <p>{repair ? "问题镜头可替换" : "可补"} {matches.items.length} 镜 · 跳过 {matches.skipped.length} 镜 · 不生成新媒体</p>
    {editing && matches.request && <ShotChoice project={p} scene={editing} batch={matches.request} checked={chosen}
      disabled={disabled || stale} close={() => edit(undefined)} accept={accept}/>}
    {!editing && notice && <p role="status" className="pr-match-notice">{notice}</p>}
    {current && <div className="pr-matches">
      <div className="pr-match-list" aria-label="逐镜匹配结果">
        {matches.items.map((item, n) => {
          const i = item.scene_index
          return <div key={i} data-active={index === n}>
            <input type="checkbox" aria-label={"采用第 " + i + " 镜候选短片"} checked={selected.includes(i)}
              disabled={disabled || stale || !!editing} onChange={e => {
                focus(n)
                set(e.target.checked ? [...selected, i] : selected.filter(x => x !== i))
              }} />
            <button type="button" disabled={!!editing} aria-pressed={index === n} onClick={() => focus(n)}>
              <strong>第 {i} 镜 · {+(item.end - item.offset).toFixed(3)} 秒{item.previous ? " · 替换 V" + item.previous : ""}</strong>
              <span title={item.source}>{item.source}</span>
              <small>{matches.request?.overrides.find(o => o.scene_index === i)?.clip_id && "已指定 · "}
                入点 {item.offset} 秒</small>
              <small>{item.reason}</small>
              {!!item.cuts.length && <small>同步更新剪辑中 {item.cuts.length} 处引用</small>}
            </button>
          </div>
        })}
      </div>
      <section className="pr-adopt">
        <div className="pr-row">
          <b>第 {current.scene_index} 镜 · {shot?.title || "画面对照"}</b>
          {matches.request && !editing && <button type="button" className="vs-secondary" disabled={disabled || stale}
            onClick={() => edit(current.scene_index)}><Scissors size={14}/>调整短片和入点</button>}
        </div>
        <p>{shot?.description}</p>
        {current.issue && <p className="pr-warning">{current.issue}</p>}
        {repair && current.previous_url?.startsWith("studio-clip://") &&
          <details><summary>对比当前 V{current.previous} 原片</summary>
            <ClipPlayer key={current.previous_url} project={p.id} url={current.previous_url} label="待替换原片"
              ranges={p.review.review_ranges?.[current.scene_index]} />
          </details>}
        <ClipPlayer key={current.receipt} project={p.id} url={current.video_url} label="匹配候选预览"
          ranges={candidateRanges(current)} />
        <small>原片 {current.source_duration.toFixed(2)} 秒 · {current.size} · 采用 {current.offset}–{current.end} 秒</small>
        <p>{current.source}</p>
        {current.edit_changes?.length ? current.edit_changes.map(change =>
          <small key={change.position}>剪辑第 {change.position} 段 · 原入点 {change.previous_in} 秒 → 新范围 {change.clip_in}–{change.end} 秒</small>
        ) : !!current.cuts.length && <p>同步保留剪辑区间 · {current.cuts.map(c =>
          c.clip_in + "–" + +(c.clip_in + c.duration).toFixed(3) + " 秒").join("、")}</p>}
      </section>
    </div>}
    {!!matches.skipped.length && <details className="pr-preview" open={!current}>
      <summary>跳过的镜头与原因 · {matches.skipped.length} 镜</summary>
      {matches.skipped.map(r => <div className="pr-row" key={r.scene_index}>
        <p>第 {r.scene_index} 镜 · {r.reason}</p>
        {matches.request && !editing && matches.adjustable?.includes(r.scene_index) &&
          <button className="vs-secondary" disabled={disabled || stale}
            onClick={() => edit(r.scene_index)}>调整第 {r.scene_index} 镜</button>}
      </div>)}
    </details>}
    {stale && <p className="vs-error" role="alert">项目已变化，请重新匹配。</p>}
    {current && <>
      <small>请核对画面后逐项勾选。匹配依据为素材版本、画幅和时长。采用后保留旧片、参考帧与声音，所选镜头质检及全片时间线、合成、归档待更新。仍需单独审片。</small>
      {follow && <p>采用后可预览{deliveryLabel(follow)}。只使用勾选项和已有片段，执行前仍需确认。</p>}
      {automatic && <p className="pr-warning">已开启一次自动交付。确认采用后，符合原任务条件即导出本地 MP4。选择「采用并预览」会取消本次自动交付。</p>}
      <div className="pr-row">
        <button className="vs-secondary" disabled={!ready} onClick={() => apply(chosen, false)}>
          确认采用 {chosen.length} 段
        </button>
        {(canResume || follow) && <button className="vs-primary" disabled={!ready} onClick={() => apply(chosen, true)}>
          {follow ? follow.deliverable === "manifest" ? "采用并预览剪辑清单" : "采用并预览 MP4 交付" : "采用并预览剩余步骤"}
        </button>}
      </div>
    </>}
  </div>
}

export function ClipAdoption({project: p, disabled, update, clipId, initial, follow, resume}: Omit<Shared, "update"> & {
  clipId: string; initial?: Adoption; update: (p: Project, scene: number) => void
  follow?: (p: Project) => void; resume?: (p: Project) => void
}) {
  const [scene, choose] = useState(initial?.scene_index ?? p.valid.storyboard?.[0] ?? 1)
  const [offset, trim] = useState(initial?.offset ?? 0)
  const [proposal, preview] = useState(initial)
  const [error, fail] = useState("")
  const [pending, wait] = useState(false)
  const [notice, show] = useState("")
  const [approvedEdit, approveEdit] = useState("")
  const current = proposal?.revision === p.revision && proposal.clip_id === clipId &&
    proposal.scene_index === scene && proposal.offset === offset ? proposal : null
  const locked = p.locks.video_generation?.includes(scene)
  const sync = !!current?.sync_receipt && current.sync_receipt === approvedEdit
  const needsEdit = current?.edit_affected && !sync
  const shots = p.outputs.storyboard?.filter(s => p.valid.storyboard?.includes(s.scene_index)) ?? []
  async function apply(continueDelivery = false) {
    wait(true); fail(""); show("")
    const path = "/projects/" + p.id + "/asset-clips/adopt"
    const data = {revision:p.revision, scene_index:scene, offset, clip_id:clipId}
    try {
      if (!current) preview(await call<Adoption>(path + "/preview", data))
      else {
        const options = new URLSearchParams()
        if (sync) options.set("sync_edit", "true")
        if (p.auto_delivery?.enabled && (continueDelivery || follow || needsEdit)) options.set("manual", "true")
        const result = await call<Project>(path + (options.size ? "?" + options : ""), data,
          sync ? current.sync_receipt : current.receipt)
        update(result, scene)
        preview(undefined)
        show("已采用到第 " + scene + " 镜，旧版可在镜头素材中恢复。")
        if (!needsEdit && result.run?.status !== "running") (continueDelivery ? resume : follow)?.(result)
      }
    } catch (e) {fail(e instanceof Error ? e.message : "采用失败")}
    finally { wait(false) }
  }
  if (!shots.length) return <small>制作分镜后可采用到镜头。</small>
  return <div className="pr-adopt">
    <div className="pr-row">
      <label className="vs-field">采用到镜头
        <select value={scene} disabled={disabled || pending} onChange={e => { choose(+e.target.value); approveEdit(""); show(""); fail("") }}>
          {shots.map(s => <option key={s.scene_index} value={s.scene_index}>第 {s.scene_index} 镜 · {s.duration} 秒</option>)}
        </select>
      </label>
      <label className="vs-field">入点（秒）
        <input type="number" min={0} step={.1} max={1800} value={offset} disabled={pending || disabled}
          onChange={e => {trim(+e.target.value); approveEdit(""); show(""); fail("")}}/>
      </label>
    </div>
    {locked && <small className="pr-warning">目标镜头已锁定</small>}
    {current && <>
      {initial && <div className="pr-comparison">
        {current.previous_url?.startsWith("studio-clip://") && <ClipPlayer project={p.id} url={current.previous_url} label="原镜头"/>}
        <ClipPlayer project={p.id} url={current.video_url} label="候选短片" ranges={candidateRanges(current, sync)}/>
      </div>}
      <strong>{current.previous ? "替换 V" + current.previous : "添加片段"} · {current.offset}–{current.end} 秒</strong>
      <p>{current.source}</p>
      <small>{current.size} · 原长 {current.source_duration.toFixed(2)} 秒 · {current.materials.map(m => m.name + " v" + m.version).join("、")}</small>
      <small>只更新本镜视频，保留参考帧、声音和其他镜头。该镜质检与全片时间线、合成和归档需更新。不调用生成服务。</small>
      {current.sync_receipt && current.edit_changes && <section className="pr-preview">
        <label className="pr-row">
          <input type="checkbox" checked={sync} disabled={disabled || pending}
            onChange={e => approveEdit(e.target.checked ? current.sync_receipt! : "")} />
          同步替换剪辑台中的 {current.edit_changes.length} 处引用
        </label>
        <small>相对新入点保留原裁切，顺序、转场和混音不变。</small>
        <div className="pr-relinks">
          {current.edit_changes.map(c => <div key={c.position}>
            <b>第 {c.position} 段</b><span>原入点 {c.previous_in} 秒</span><span>新范围 {c.clip_in}–{c.end} 秒</span>
          </div>)}
        </div>
      </section>}
      {needsEdit && <p className="pr-warning">{current.edit_issue && current.edit_issue + "。"}仅采用到镜头后，需在剪辑台重新指定该镜版本，再预览清单或导出。</p>}
    </>}
    {initial?.delivery && follow && !needsEdit && <p>确认后预览{deliveryLabel(initial.delivery)}。不会自动开始执行。</p>}
    {current && p.auto_delivery?.enabled && <p className="pr-warning">{follow || needsEdit
      ? "本次采用会取消已开启的自动交付，保留手动预览。"
      : "已开启一次自动交付。确认采用后，符合原任务条件即导出本地 MP4。" + (resume ? "选择「采用并预览」会取消本次自动交付。" : "")}</p>}
    <div className="pr-row">
      <button className={current ? "vs-primary" : "vs-secondary"} disabled={disabled || locked || pending || offset < 0} onClick={() => apply()}>
        <Scissors size={14}/> {!current ? "预览采用范围" : needsEdit ? "仅采用到第 " + scene + " 镜" :
          follow ? initial?.delivery?.deliverable === "mp4" ? "确认采用并预览 MP4 交付" : "确认采用并预览剪辑清单"
            : sync ? "确认采用并同步剪辑" : "确认采用到第 " + scene + " 镜"}
      </button>
      {current && !needsEdit && resume && initial?.delivery?.deliverable !== "mp4" &&
        <button className="vs-secondary" disabled={disabled || locked || pending}
        onClick={() => apply(true)}>采用并预览剩余步骤</button>}
    </div>
    {error && <p className="vs-error" role="alert">{error}</p>}
    {notice && <small role="status">{notice}</small>}
  </div>
}

type NewSelection = Omit<SavedSelection, "id" | "name" | "cards">
type Resolved = SavedSelection & {errors:string[]; notes:string[]; current_revision:number}
export function Selections({project, disabled, update, current, blocked, load}: Shared & {
  current: NewSelection; blocked:boolean; load: (selection: SavedSelection) => void
}) {
  const [name, rename] = useState("")
  const [record, set] = useState<Resolved>()
  const [working, wait] = useState(false)
  const [message, say] = useState("")
  const path = "/projects/" + project.id + "/selections"
  async function work(id?: string) {
    wait(true); set(undefined); say("")
    try {
      if (id) set(await call<Resolved>(path + "/" + id))
      else {
        update(await call<Project>(path, {...current, name, revision:project.revision}))
        rename(""); say("已保存到项目，可跨设备载入。")
      }
    } catch(e) {say(e instanceof Error ? e.message : "无法保存或读取方案")}
    finally {wait(false)}
  }
  return <details className="pr-choices">
    <summary><Bookmark size={14}/> 选材方案 · {project.selections?.length || 0}</summary>
    <div className="pr-row">
      <label className="vs-field">方案名称<input value={name} placeholder="如 雨夜追车" maxLength={48} onChange={e => rename(e.target.value)} /></label>
      <button className="vs-secondary" disabled={working || disabled || blocked || !name.trim()} onClick={() => work()}>保存方案</button>
    </div>
    <small>记录当前连线顺序、素材版本、视角与创作内容。</small>
    {!!project.selections?.length && <label className="vs-field">检查已有方案
      <select disabled={working || disabled} value={record?.id || ""} onChange={e => e.target.value ? work(e.target.value) : set(undefined)}>
        <option value="">请选择</option>
        {[...project.selections].reverse().map(s => <option key={s.id} value={s.id}>{s.name} · {s.output === "clip" ? "短片" : "剧本"}</option>)}
      </select>
    </label>}
    {record && <>
      <p>{record.action}</p>
      {record.cards.map((c,i) => <small key={i}>{i+1}. {c.name} v{c.version} · {c.references.map(r => r.view).join("、") || "文字"}</small>)}
      {[...record.errors,...record.notes].map(s => <p key={s} className="pr-warning">{s}</p>)}
      <button className="vs-secondary" disabled={disabled || working || !!record.errors.length || record.current_revision !== project.revision}
        onClick={() => {load(record); set(undefined); say("已载入到画布，未提交生成。")}}>
        {record.notes.length ? "按当前版本载入" : "载入连线与内容"}</button>
    </>}
    {message && <small role="status">{message}</small>}
  </details>
}
