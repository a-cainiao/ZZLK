import { useEffect, useRef, useState } from "react"
import { ImagePlus, LoaderCircle } from "lucide-react"
import { call, referenceUrl, type ArtworkInput, type AssetCard, type Budgets, type Project } from "./client"
import { AssetBudget } from "./AssetBudget"

type Estimate = {
  prompt: string
  ratio: string
  model: string
  input_count: number
  references: string[]
  inputs?: ArtworkInput[]
  source_label: string
  confirmation: string
  errors?: string[]
  task_budget?: Budgets["goal"]
  models_revision: string
  revision: number
}
export type ArtworkChoices = { view: string; identity_source: string; use_card_references: boolean }
export type ArtworkPreview = Estimate & ArtworkChoices & { card_id: string }

export const views = {
  role: ["三视图", "正面全身", "左侧面", "背面", "面部特写"],
  scene: ["空间全景", "外立面", "庭院全景", "室内全景", "反向视角"],
  object: ["基准图", "正面", "侧面", "细节特写"],
  style: ["风格参考"],
}

export function defaultChoices(kind: AssetCard["kind"], initial?: ArtworkPreview): ArtworkChoices {
  return { view: initial?.view ?? views[kind][0], identity_source: initial?.identity_source ?? "auto",
    use_card_references: initial?.use_card_references ?? true }
}

function order(project: Project, card: AssetCard, choices: ArtworkChoices) {
  return { revision: project.revision, card_id: card.id, view: choices.view, identity_source: choices.identity_source,
    ...(!choices.use_card_references ? { use_card_references: false } : {}) }
}

export async function previewArtwork(project: Project, card: AssetCard, modelsRevision: string,
  choices: ArtworkChoices): Promise<ArtworkPreview> {
  const data = order(project, card, choices)
  const estimate = await call<Estimate>("/projects/" + project.id + "/asset-image/preview", data, undefined, modelsRevision)
  return { ...estimate, ...data, ...choices }
}

type Props = {
  project: Project
  card: AssetCard
  modelsRevision: string
  initial?: ArtworkPreview
  choices: ArtworkChoices
  setChoices: (value: ArtworkChoices) => void
  editGuides: () => void
  onUpdate: (project: Project) => void
  adopt: (references: AssetCard["references"]) => void
}

export function Artwork({ project, card, modelsRevision, onUpdate, adopt, initial, choices, setChoices, editGuides }: Props) {
  const { view, identity_source: identity, use_card_references: useCard } = choices
  const guides = project.artwork_guides?.[card.id] || []
  const additional = card.references.filter((r) => !guides.some((g) => g.key === r.key))
  const looks = card.kind === "role" && card.character_id && card.look && !card.references.length
    ? project.assets.filter((c) => c.locked && c.character_id === card.character_id && c.references.length)
    : []
  const [estimate, setEstimate] = useState<Estimate | undefined>(initial)
  const details = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (estimate) details.current?.scrollIntoView({ block: "nearest" })
  }, [estimate])
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const job = project.artwork?.card_id === card.id ? project.artwork : undefined
  const running = job?.status === "running"
  const candidates = project.artwork_candidates?.filter((r) => r.card_id === card.id).reverse() || []
  const result = useRef<HTMLDivElement>(null)
  const inProgress = useRef(running)
  useEffect(() => {
    if (inProgress.current && !running) result.current?.scrollIntoView({ block: "nearest" })
    inProgress.current = running
  }, [running])
  const expired = estimate && (estimate.revision !== project.revision || estimate.models_revision !== modelsRevision)
  function choose(update: Partial<ArtworkChoices>) {
    setChoices({ ...choices, ...update })
    setEstimate(undefined)
    setError("")
  }
  async function request(confirmed = false) {
    if (pending || running || (confirmed && (!estimate?.confirmation || expired))) return
    setError("")
    setPending(true)
    const path = "/projects/" + project.id + "/asset-image/"
    const data = order(project, card, choices)
    try {
      if (confirmed) {
        const updated = await call<Project>(path + "run", data, estimate?.confirmation, modelsRevision)
        setEstimate(undefined)
        onUpdate(updated)
      } else {
        setEstimate(await previewArtwork(project, card, modelsRevision, choices))
      }
    } catch (e) {
      setEstimate(undefined)
      setError(e instanceof Error ? e.message : "无法获取基准图任务，请刷新并核对记录。")
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="artwork">
      <div className="art-kinds art-angles">
        {views[card.kind].map((label) =>
          <button key={label} aria-pressed={view === label} disabled={pending || running} onClick={() => choose({ view: label })}>
            {label}
          </button>)}
      </div>
      {view.includes("三视图") && <small>一张 16:9 设定稿，同一角色正面、侧面、背面并排。也可分别上传三张并标注视角。</small>}
      {additional.length < card.references.length && <small>与本卡基准图重复的图片只发送一次，按上方的生图参考用途使用。</small>}
      {!!additional.length && project.artwork_parts && <label className="art-lock">
        <input type="checkbox" checked={useCard} disabled={pending || running}
          onChange={(e) => choose({ use_card_references: e.target.checked })} />
        同时参考本卡已采用的 {additional.length} 张基准图
      </label>}
      {!!looks.length && <label className="vs-field">同角色定妆参考
        <select value={identity} disabled={pending || running} onChange={(e) => choose({ identity_source: e.target.value })}>
          <option value="auto">{looks.length === 1 ? "自动沿用 · " + (looks[0].look || "默认造型") : "有多个造型，请指定要沿用的版本"}</option>
          {looks.length > 1 && looks.map((other) => <option key={other.id} value={other.id}>
            {other.name} · {other.look || "默认造型"} · v{other.version}
          </option>)}
          <option value="">{guides.length ? "不沿用其他造型" : "只用文字设定"}</option>
        </select>
        <small>只借用人物外形，新服装按本卡设计。旧图不会直接绑定到新造型的镜头。</small>
      </label>}
      <div className="artwork-controls">
        <label>视角
          <input maxLength={40} value={view} placeholder="例如 正面半身" disabled={pending || running}
            onChange={(e) => choose({ view: e.target.value })} />
        </label>
        <button type="button" className="vs-secondary" disabled={!view.trim() || pending || running}
          onClick={() => request()}>
          {pending || running ? <LoaderCircle size={14} className="animate-spin" /> : <ImagePlus size={14} />}
          预览基准图方案
        </button>
      </div>
      {estimate && (
        <div className="artwork-estimate" ref={details}>
          <strong>{card.name} · 候选基准图 · 1 张 · {estimate.ratio || project.settings.ratio}</strong>
          {!card.locked && <small>已保存为素材草稿。采用图片并锁定后，才会用于镜头。</small>}
          <small>预览不调用模型。确认后会向图片模型发送以下提示词{estimate.input_count ? "和 " + estimate.input_count + " 张输入图" : ""}。</small>
          {project.artwork_parts && <button className="vs-secondary" disabled={pending} onClick={editGuides}>
            <ImagePlus size={14} aria-hidden="true" />{guides.length ? "调整生图参考" : "添加生图参考"}
          </button>}
          {estimate.source_label && <b>定妆参考 · {estimate.source_label}</b>}
          {!!estimate.references?.length && <div className="artwork-inputs">
            {estimate.references.map((key, i) => {
              const input = estimate.inputs?.[i]
              return <a key={key} href={referenceUrl(project.id, key)} target="_blank" rel="noreferrer">
                <img alt={"输入基准图 " + (i + 1)} src={referenceUrl(project.id, key)} />
                <b>图 {i + 1} · {input?.label || "基准图"}</b>
                <small>{input?.source === "guide" ? "生图参考" : input?.source === "identity" ? "旧造型" : "本卡基准图"}</small>
                {input?.note && <small className="dg-note" title={input.note}>{input.note}</small>}
              </a>
            })}
          </div>}
          <pre>{estimate.prompt}</pre>
          {expired ? <p>设置或项目已变化，请重新预览。</p> : <>
            <AssetBudget kind="images" budget={estimate.task_budget} armed={project.auto_delivery?.enabled}/>
            {!estimate.model && <small>真实生图未开启。需要生成时，请在「设置 → 图片与视频」中设置生图上限。</small>}
            {estimate.errors?.map(message => <p className="ms-caution" key={message}>{message}</p>)}
            {estimate.model && estimate.confirmation && !estimate.errors?.length && <>
              <p>{estimate.model} · 可能计费。仅保存候选图，分镜和已绑定的素材保持不变。</p>
              <button className="vs-primary" disabled={pending} onClick={() => request(true)}>
                确认付费生成 1 张基准图
              </button>
            </>}
          </>}
          <button type="button" className="vs-secondary" disabled={pending} onClick={() => setEstimate(undefined)}>
            收起方案
          </button>
        </div>
      )}
      {error && <div className="vs-error" role="alert">{error}</div>}
      {job && (job.status !== "success" || !card.references.length) &&
        <p className={job.status === "failed" ? "vs-error" : ""} role="status">{job.detail}</p>}
      {candidates.map((r, index) => {
        const url = referenceUrl(project.id, r.key)
        const added = card.references.some((item) => item.key === r.key)
        const replace = card.kind === "role" && r.view.includes("三视图") && card.references.some((item) => item.view.includes("三视图"))
        const full = !replace && card.references.length >= 6
        return (
          <div key={r.key + index} className="artwork-candidate" ref={index === 0 ? result : undefined}>
            <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={card.name + "候选图"} /></a>
            <div>
              <b>{r.view} · 素材 v{r.version}</b>
              {r.source_label && <small>定妆参考 · {r.source_label}</small>}
              <small>{r.model}</small>
              {!!r.inputs?.length && <details>
                <summary>生成时的 {r.inputs.length} 张输入图</summary>
                <div className="artwork-inputs">
                  {r.inputs.map((entry, i) => <a key={entry.key} href={referenceUrl(project.id, entry.key)}
                    target="_blank" rel="noreferrer">
                    <img alt={"候选输入 " + (i + 1)} loading="lazy" src={referenceUrl(project.id, entry.key)} />
                    <small>图 {i + 1} · {entry.label}{entry.note && " · " + entry.note}</small>
                  </a>)}
                </div>
              </details>}
              <a href={url} download>下载原图</a>
            </div>
            <button className="vs-secondary" disabled={pending || added || full}
              onClick={() => adopt([
                ...card.references.filter((item) => !replace || !item.view.includes("三视图")),
                { key: r.key, view: r.view },
              ])}>
              {added ? "已采用" : full ? "基准图已满" : replace ? "替换三视图" : "采用此图"}
            </button>
          </div>
        )
      })}
    </div>
  )
}
