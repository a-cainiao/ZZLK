import { useState } from "react"
import { CircleDollarSign, Lock, Settings2, Undo2 } from "lucide-react"
import type { Plan, Preview, Project, Resolution, Settings, VideoCatalog, VideoChoice } from "./client"
import { frameKey, ReferencePreview } from "./ReferencePreview"
import "./video-controls.css"

const resolutions: Resolution[] = ["480p", "720p", "1080p", "4k"]
export const displaySize = (value?: string) => value === "4k" ? "4K" : value
export const money = (fen?: number | null) => fen == null ? "暂无报价" : "¥" + (fen / 100).toFixed(2)
export const modelLabel = (catalog: VideoCatalog, model: string) =>
  catalog.models.find((m) => m.id === (model || catalog.default_model))?.label || "自定义"
export const choiceLabel = (catalog: VideoCatalog, spec: VideoChoice) =>
  modelLabel(catalog, spec.model) + " · " + displaySize(spec.resolution)

export function configuredChoice(catalog: VideoCatalog, settings?: Settings, scene?: number): VideoChoice {
  return (scene && settings?.video_overrides?.[scene]) || settings?.video_config || {
    model: catalog.models.some((m) => m.id === catalog.default_model) ? catalog.default_model : "",
    resolution: catalog.default_resolution,
  }
}

export function videoSummary(catalog: VideoCatalog, settings: Settings, ids: number[] = []) {
  const all = ids.length ? ids : Array.from({ length: settings.scene_count }, (_, i) => i + 1)
  const labels = new Set(all.map((id) => choiceLabel(catalog, configuredChoice(catalog, settings, id))))
  return labels.size === 1 ? [...labels][0] : "逐镜设置"
}

type PickerProps = {
  catalog: VideoCatalog
  value: VideoChoice
  onChange: (choice: VideoChoice) => void
  disabled?: boolean
  label: string
  custom?: boolean
  presets?: boolean
  batch?: {
    choices: Record<number, VideoChoice>
    onResize: (updated: Record<number, VideoChoice>) => void
  }
  ratio?: string
}
export function VideoPicker({ catalog, value, onChange, disabled, label, custom, presets, batch, ratio = "16:9" }: PickerProps) {
  const model = catalog.models.find((m) => m.id === (value.model || (custom ? "" : catalog.default_model)))
  const choices = Object.values(batch?.choices ?? {})
  const mixedModel = choices.some((s) => (s.model || catalog.default_model) !== (value.model || catalog.default_model))
  const mixedSize = choices.some((s) => s.resolution !== value.resolution)
  const mixed = mixedModel || mixedSize
  const sample = !mixed && model?.sample_fen?.[ratio]?.[value.resolution]
  const allowCustom = custom || !catalog.models.some((m) => m.id === catalog.default_model)
  const available = mixedModel ? resolutions.filter((size) => choices.every((s) =>
    (catalog.models.find((m) => m.id === s.model)?.resolutions ?? catalog.default_resolutions).includes(size)
  )) : model?.resolutions || (!custom || value.model === catalog.default_model
    ? catalog.default_resolutions : resolutions.slice(0, 2))
  function resize(resolution: Resolution) {
    if (batch && mixedModel) {
      batch.onResize(Object.fromEntries(Object.entries(batch.choices).map(([i, spec]) => [i, { ...spec, resolution }])))
    } else onChange({ ...value, resolution })
  }
  function select(id: string) {
    const next = catalog.models.find((m) => m.id === id)
    const allowed = next?.resolutions || (custom ? resolutions.slice(0, 2) : catalog.default_resolutions)
    onChange({ model: id, resolution: mixedSize ? "480p" : allowed.includes(value.resolution) ? value.resolution : "720p" })
  }
  return (
    <fieldset className="vc-picker" disabled={disabled}>
      {presets && <div className="vc-presets" role="group" aria-label="视频预设">
        {catalog.models.map((m) =>
          <button type="button" key={m.id} aria-pressed={!mixed && model?.id === m.id && value.resolution === m.recommended}
            onClick={() => onChange({ model: m.id, resolution: m.recommended })}>
            <strong>{m.preset}</strong>
            <small>{m.label} · {displaySize(m.recommended)}</small>
          </button>)}
      </div>}
      <div className="vc-select">
        <label className="vs-field">
          {label}模型
          <select aria-label={label + "模型"} value={mixedModel ? "mixed" : model?.id || ""} onChange={(e) => select(e.target.value)}>
            {mixedModel && <option value="mixed" disabled>逐镜设置</option>}
            {catalog.models.map((m) => <option key={m.id} value={m.id}>Seedance 2.0 {m.label}</option>)}
            {allowCustom && <option value="">{custom ? "自定义模型 ID" : "工作台自定义模型"}</option>}
          </select>
        </label>
        <div className="vs-field">
          <span>{label}清晰度</span>
          <div className="vc-sizes" role="group" aria-label={label + "清晰度"}>
            {resolutions.map((size) =>
              <button key={size} type="button" disabled={!available.includes(size)}
                title={available.includes(size) ? displaySize(size) : mixedModel ? "部分镜头的模型不支持此清晰度" : "当前模型不支持此清晰度"}
                aria-pressed={!mixedSize && value.resolution === size} onClick={() => resize(size)}>
                {displaySize(size)}
              </button>)}
          </div>
        </div>
      </div>
      {mixedModel && <small>只调清晰度会保留各镜头的模型。选择预设、模型或下方价格会统一规格。</small>}
      {custom && !model && <label className="vs-field">
        视频模型 ID
        <input autoComplete="off" maxLength={160} value={value.model} list="models-volcengine"
          onChange={(e) => onChange({ ...value, model: e.target.value })} placeholder="输入已开通的完整模型 ID" />
      </label>}
      {!mixed && !model && <small>自定义模型按供应商实际计费，设置预算后无法提交没有报价的任务。</small>}
      {!mixed && value.resolution === "4k" && <small>4K 原片采用 HEVC 10bit。浏览器无法播放时可在本机生成兼容预览。</small>}
      {catalog.price_date && <details className="vc-compare">
        <summary>对比 5 秒价格 · {ratio}{typeof sample === "number" && " · 当前约 " + money(sample)}</summary>
        <table aria-label="各模型生成 5 秒的预估费用">
          <thead><tr><th>模型</th>{resolutions.map((size) => <th key={size}>{displaySize(size)}</th>)}</tr></thead>
          <tbody>{catalog.models.map((m) =>
            <tr key={m.id}>
              <th scope="row">{m.label}</th>
              {resolutions.map((size) => {
                const price = m.sample_fen?.[ratio]?.[size]
                return <td key={size}>{price == null ? "—" :
                  <button type="button" onClick={() => onChange({ model: m.id, resolution: size })}
                    aria-label={"选择 " + m.label + " " + displaySize(size) + "，5 秒约 " + money(price)}
                    aria-pressed={!mixed && model?.id === m.id && value.resolution === size}>{money(price)}</button>
                }</td>
              })}
            </tr>
          )}</tbody>
        </table>
        <small>点价格选择规格。按方舟 {catalog.price_date} 公开单价估算，实际费用以账单为准。</small>
      </details>}
    </fieldset>
  )
}

export function SavedFrameReview({ preview, project, disabled, review }: {
  preview: Preview
  project: Project
  disabled: boolean
  review: (ids: number[]) => void
}) {
  const [checked, setChecked] = useState<number[]>([])
  const { plan, scopes } = preview
  if (plan.resume_id || plan.changes?.length || plan.revision !== project.revision) return null
  const frames = (project.outputs.generate_ref_images || []).filter((frame) => {
    const i = frame.scene_index
    const mode = project.settings.frame_overrides?.[i] || project.settings.frame_mode
    return scopes.video_generation?.includes(i) && project.valid.storyboard?.includes(i) &&
      !project.valid.generate_ref_images?.includes(i) && !project.retained_first?.includes(i) &&
      !!frameKey(frame.first_frame_url) && (!(frame.last_frame_url || mode === "first_last_frame") || !!frameKey(frame.last_frame_url))
  })
  if (!frames.length) return null
  const selected = frames.map((f) => f.scene_index).filter((i) => checked.includes(i))
  return <details className="vc-review">
    <summary>核对已有参考图 · {frames.length} 镜待更新</summary>
    <p>请对照当前分镜，勾选仍符合要求的旧图。沿用会保留原来的素材记录，新造型和场景改动不会出现在旧图中。</p>
    <div className="vc-review-list">
      {frames.map((frame) => {
        const i = frame.scene_index
        const shot = project.outputs.storyboard?.find((row) => row.scene_index === i)
        const picked = checked.includes(i)
        return <article key={i} data-selected={picked}>
          <label className="vc-check">
            <input type="checkbox" disabled={disabled} aria-label={"确认沿用第 " + i + " 镜参考图"} checked={picked}
              onChange={() => setChecked(picked ? checked.filter((n) => n !== i) : [...checked, i])} />
            第 {i} 镜 · {shot?.title || "沿用已存参考图"}
          </label>
          <p>{shot?.first_frame_intent || shot?.description}</p>
          <div className="ref-list">
            <ReferencePreview projectId={project.id} imageKey={frameKey(frame.first_frame_url)} title={"第 " + i + " 镜首帧"} />
            {frame.last_frame_url && <ReferencePreview projectId={project.id} imageKey={frameKey(frame.last_frame_url)}
              title={"第 " + i + " 镜尾帧"} />}
          </div>
        </article>
      })}
    </div>
    <div className="vc-heading">
      <small>只更新勾选的镜头，不调用模型。</small>
      <button className="vs-secondary" disabled={disabled || !selected.length} onClick={() => review(selected)}>
        沿用并预览所选 {selected.length} 镜
      </button>
    </div>
  </details>
}

export function VideoPreview({ preview, catalog, project, busy, pendingPlan, inspect, limit, settings }: {
  preview: Preview
  catalog: VideoCatalog
  project: Project
  busy: boolean
  pendingPlan?: Plan
  inspect: (p: Plan) => void
  limit: number
  settings?: () => void
}) {
  const plan = preview.plan
  const bill = preview.video_plan
  if (!bill) return null
  const deferred = preview.goal?.deferred.video_generation?.length || 0
  const later = preview.after_pause?.video_generation?.length || 0
  const selected = plan.resume_scenes ?? (plan.scene_indexes.length ? plan.scene_indexes : Array.from({ length: plan.settings.scene_count }, (_, i) => i + 1))
  const choice = (i: number) => plan.video_choices?.[i] || plan.video_choice || configuredChoice(catalog, plan.settings, i)
  const mixed = new Set(selected.map((id) => choiceLabel(catalog, choice(id)))).size > 1
  const overrides = !!plan.video_choice || !!Object.keys(plan.video_choices || {}).length
  const shorts = bill.items.filter((item) => item.short)
  const extraSeconds = (bill.request_seconds ?? bill.seconds) - bill.seconds
  const previous = project.outputs.video_generation?.filter((s) => bill.items.some((i) => i.scene_index === s.scene_index)
    && s.video_url.startsWith("studio-clip://")) || []
  const reset = () => inspect({ ...plan, video_choice: null, video_choices: {} })
  return (
    <section className="vc-quote" aria-label="视频规格与费用" aria-busy={!!pendingPlan}>
      <div className="vc-heading">
        <strong><CircleDollarSign size={17} />{later ? "断点后核价" : deferred ? "参考帧通过后核价" : plan.real_video ? "视频预估费用" : "按真实生成估算"}</strong>
        <b aria-live="polite">{pendingPlan ? "核价中…" : later ? later + " 段待继续" : deferred ? deferred + " 段待审图" : money(bill.estimated_fen)}</b>
      </div>
      <div className="vc-heading">
        <span>{bill.items.length} 段 · {extraSeconds > 0 ? "成片 " + bill.seconds + " 秒 · 生成 " + bill.request_seconds + " 秒" :
          bill.seconds + " 秒"} · {plan.settings.ratio}
          {bill.budget_fen != null && " · 预算 " + money(bill.budget_fen)}</span>
        {!plan.real_video && <em>模拟不扣费</em>}
      </div>
      {!plan.resume_scenes && <div className="vc-heading">
        <span>{mixed ? "逐镜设置 · 调整仅对本次生效" : overrides ? "仅本次运行使用" : "沿用项目与镜头设置"}</span>
        {overrides && <button className="vc-link" disabled={busy} onClick={reset}><Undo2 size={13} />恢复默认</button>}
      </div>}
      {!plan.resume_scenes && <VideoPicker catalog={catalog} value={choice(selected[0])} label="本次视频" disabled={busy} presets ratio={plan.settings.ratio}
        batch={{ choices: Object.fromEntries(selected.map((i) => [i, choice(i)])),
          onResize: (video_choices) => inspect({ ...plan, video_choice: null, video_choices }) }}
        onChange={(video_choice) => inspect({ ...plan, video_choice, video_choices: {} })} />}
      {!!shorts.length && <div className="vc-short">
        <label className="vc-check">
          <input type="checkbox" checked={!!(pendingPlan ?? plan).pad_short_video} disabled={busy || !!plan.resume_scenes}
            onChange={(e) => inspect({ ...plan, pad_short_video: e.target.checked })} />
          短镜按 4 秒生成，合成时裁到原时长
        </label>
        <small>第 {shorts.map((s) => s.scene_index).join("、")} 镜不足 4 秒。
          {extraSeconds > 0 ? "本次多计费 " + extraSeconds + " 秒。" : "勾选后按 4 秒原片重新核价。"}
          合成只取开头，动作或尾帧可能被裁掉，请检查原片。</small>
      </div>}
      {!later && !deferred && bill.items.length === 0 && plan.reuse_valid && <small>没有需要补做的视频。要重做同规格的片段，请取消下方「复用有效结果」。</small>}
      {bill.items.length > 0 && <details className="vc-lines" open={mixed || bill.items.length <= 3}>
        <summary>逐镜费用明细 · {bill.items.length} 段</summary>
        <div>
          {bill.items.map((row) =>
            <div className="vc-line" key={row.scene_index}>
              <span>第 {row.scene_index} 镜</span>
              <span title={row.model}>{choiceLabel(catalog, row)}<small>{row.size} {row.mode === "first_last_frame" ? "首尾帧" : "首帧"}</small></span>
              <span>{row.provisional ? "约 " : ""}{row.duration} 秒
                {row.request_duration && row.request_duration > row.duration && <small>计费 {row.request_duration} 秒</small>}</span>
              <b>{money(row.estimated_fen)}</b>
            </div>)}
        </div>
        <small>按方舟 {bill.price_date} 公开单价估算，仅含视频生成。实际用量以账单为准。</small>
      </details>}
      {bill.items.some((item) => item.provisional) && <small>按全片平均分配时长预估。若新分镜时长有变化，提交真实视频前将暂停核价。</small>}
      {previous.length > 0 && <p className="ms-caution">第 {previous.map((s) => s.scene_index).join("、")} 镜已有原片。
        {plan.real_video ? "重新生成会再次计费，画面可能变化。" : "本次仅生成模拟占位。"}可在镜头素材切回旧版。</p>}
      {!plan.real_video && bill.issues.map((message, i) => <p key={i} className="ms-caution">{message}</p>)}
      {plan.reuse_valid && !plan.resume_scenes && <label className="vc-check">
        <input type="checkbox" checked={!!(pendingPlan ?? plan).keep_existing_video} disabled={busy}
          onChange={(e) => inspect({ ...plan, keep_existing_video: e.target.checked })} />
        即使规格不同也保留已有有效片段
      </label>}
      <div className="ms-preview-limit">
        {limit > 0 ? <label>
          <input type="checkbox" checked={!!(pendingPlan ?? plan).real_video} disabled={busy || !!plan.resume_scenes || (!!plan.resume_id && !project.run?.plan.real_video)}
            onChange={(e) => inspect({ ...plan, real_video: e.target.checked })} />{" "}
          {later ? "断点后预览真实视频费用" : deferred ? "审图后预览真实视频费用" : "本次使用真实视频生成"}（上限 {limit} 段）
        </label> : <span>真实视频已关闭</span>}
        {settings && <button disabled={busy} onClick={settings}><Settings2 size={15} />调整视频上限</button>}
      </div>
    </section>
  )
}

export function ExportControls({ plan, inspect, busy }: { plan: Plan; inspect: (p: Plan) => void; busy: boolean }) {
  return <section className="vc-export">
    <label className="vs-field">导出清晰度
      <select value={plan.export_resolution || "auto"} disabled={busy}
        onChange={(e) => inspect({ ...plan, export_resolution: e.target.value as Plan["export_resolution"] })}>
        <option value="auto">默认 · {plan.settings.ratio === "1:1" ? "1080 × 1080" : "720p"}</option>
        {resolutions.map((key) => <option value={key} key={key}>{displaySize(key)}</option>)}
      </select>
    </label>
    <label className="vc-check"><input type="checkbox" disabled={busy} checked={!!plan.export_enhance}
      onChange={(e) => inspect({ ...plan, export_enhance: e.target.checked })} />放大片段时轻度锐化</label>
    <small>仅影响本地 MP4 合成，不会重新生成镜头。放大无法恢复原片缺失的细节。</small>
  </section>
}

export function VideoSettings({ project, catalog, initial, busy, onSave }: {
  project: Project
  catalog: VideoCatalog
  initial: number[]
  busy: boolean
  onSave: (settings: Settings, ids?: number[]) => void
}) {
  const shots = project.status.storyboard === "success" ? project.outputs.storyboard || [] : []
  const [ids, select] = useState(initial)
  const [batch, setBatch] = useState(!!initial.length && !!shots.length)
  const [settings, edit] = useState(project.settings)
  const overrides = settings.video_overrides || {}
  const value = configuredChoice(catalog, settings, batch ? ids[0] : undefined)
  const summary = videoSummary(catalog, settings, ids)
  const count = Object.keys(overrides).length
  const locked = project.locks.video_generation || []
  const target = batch ? ids : shots.map((s) => s.scene_index)
  const canRun = target.some((id) => !locked.includes(id))
  const dirty = JSON.stringify(settings) !== JSON.stringify(project.settings)
  function apply(spec: VideoChoice | null) {
    if (!batch) return edit({ ...settings, video_config: spec })
    const updated = { ...overrides }
    for (const id of ids) {
      if (spec) updated[id] = spec
      else delete updated[id]
    }
    edit({ ...settings, video_overrides: updated })
  }
  return <section className="vc-settings">
    <div className="ms-tabs">
      <button aria-pressed={!batch} disabled={busy} onClick={() => setBatch(false)}>项目默认</button>
      <button aria-pressed={batch} disabled={busy || !shots.length} onClick={() => setBatch(true)}>按镜头设置 · {count}</button>
    </div>
    {batch ? <>
      <div className="vc-heading">
        <strong>已选 {ids.length} 镜{ids.length > 0 && " · " + summary}</strong>
        <button className="vc-link" disabled={busy} onClick={() => select(ids.length === shots.length ? [] : shots.map((s) => s.scene_index))}>
          {ids.length === shots.length ? "清空选择" : "全选镜头"}
        </button>
      </div>
      <div className="vc-shots">
        {shots.map((s) => {
          const i = s.scene_index
          const has = ids.includes(i)
          return <label key={i} data-selected={has}>
            <input type="checkbox" checked={has} disabled={busy} aria-label={"选择第 " + i + " 镜视频"}
              onChange={() => select(has ? ids.filter((id) => id !== i) : [...ids, i].sort((a, b) => a - b))} />
            <span>第 {i} 镜</span>
            <span title={s.title || s.description}>{s.title || s.description}</span>
            <span>{s.duration} 秒</span>
            <b data-custom={!!overrides[i]}>{choiceLabel(catalog, configuredChoice(catalog, settings, i))}
              {locked.includes(i) ? <Lock size={12} /> : !overrides[i] && <small>默认</small>}</b>
          </label>
        })}
      </div>
      <small>勾选镜头后选择下方规格，可分批调整。预览时跳过已锁定的视频。</small>
    </> : <small>用于全片和素材画布的下一次生成。{count ? "已有 " + count + " 镜单独指定了规格，将继续使用各自设置。" : "可以为重点镜头单独设定更高清晰度。"}</small>}
    <VideoPicker catalog={catalog} value={value} onChange={apply} presets disabled={busy || (batch && !ids.length)}
      ratio={settings.ratio}
      batch={batch ? { choices: Object.fromEntries(ids.map((i) => [i, configuredChoice(catalog, settings, i)])),
        onResize: (updated) => edit({ ...settings, video_overrides: { ...overrides, ...updated } }) } : undefined}
      label={batch ? "选中镜头" : "项目视频"} />
    <div className="vc-heading">
      <small>{batch ? "只修改选中的镜头" : settings.video_config ? "已指定项目默认" : "跟随工作台默认"}</small>
      <button className="vc-link" disabled={busy || (batch ? !ids.some((i) => overrides[i]) : !settings.video_config)}
        onClick={() => apply(null)}><Undo2 size={14} />{batch ? "恢复项目默认" : "跟随工作台"}</button>
    </div>
    <div className="vs-foot">
      <span>{dirty ? "规格尚未保存" : "保存不会调用模型"}</span>
      <button className="vs-secondary" disabled={busy || !dirty} onClick={() => onSave(settings)}>保存规格</button>
      {shots.length > 0 && <button className="vs-primary" disabled={busy || !canRun}
        onClick={() => onSave(settings, target.filter((i) => !locked.includes(i)))}>
        {dirty && "保存并"}预览{batch ? "选中镜头" : "全片"}
      </button>}
    </div>
  </section>
}
