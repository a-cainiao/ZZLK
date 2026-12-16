import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Box, ImagePlus, Landmark, Palette, Sparkles, Upload, UserRound } from "lucide-react"
import { assetKinds, call, referenceUrl, type AssetCard, type AssetRequirement, type Catalog, type Project } from "./client"

const icons = { role: UserRound, scene: Landmark, object: Box, style: Palette }
const states = { missing: "待建卡", draft: "待确认", text: "缺基准图", ready: "有基准图", conflict: "选择版本" }

export function cardMatches(card: AssetCard, query: string) {
  const text = [card.name, ...(card.aliases || []), card.look, assetKinds[card.kind]].join(" ").toLowerCase()
  return text.includes(query.trim().toLowerCase())
}

export function AssetName({ projectId, card }: { projectId: string; card: AssetCard }) {
  const Icon = icons[card.kind]
  return <>
    {card.references[0] ? <img alt="" src={referenceUrl(projectId, card.references[0].key)} /> :
      <span><Icon size={18} /></span>}
    <div>
      <strong>{card.name}{card.look && " · " + card.look}</strong>
      <small>{assetKinds[card.kind]} · v{card.version} · {!card.locked && "草稿"}
        {card.references.length ? (card.locked ? "" : " · ") + card.references.length + " 张图" : card.locked && "仅文字"}</small>
    </div>
  </>
}

export type CardAction = "preview" | "review" | "guides" | File[]
export type OpenCard = (item: AssetRequirement, action?: CardAction) => void

export function choosePictures(onPick: (files: File[]) => void) {
  // Open from the click event itself. Cancelling the picker changes no project data.
  const picker = document.createElement("input")
  picker.type = "file"
  picker.multiple = true
  picker.accept = ".jpg,.jpeg,.png,.webp"
  picker.onchange = () => {
    if (picker.files?.length) onPick(Array.from(picker.files))
  }
  picker.click()
}

export function AssetChecklist({ project, open, disabled }: {
  project: Project
  open: OpenCard
  disabled: boolean
}) {
  const rows = project.asset_plan || []
  return (
    <div className="art-checklist">
      {rows.some((r) => r.status === "missing") &&
        <small>点名称可先改设定。AI 生图先预览，确认前不扣费。手动上传可直接用作基准图。</small>}
      {rows.map((item) => {
        const multiple = item.card_ids.length > 1
        const card = multiple ? undefined : project.assets.find((c) => c.id === item.card_ids[0])
        const ref = card?.references[0]
        const guides = card && project.artwork_guides?.[card.id]
        const candidate = card && !ref && project.artwork_candidates?.filter(
          (r) => r.card_id === card.id && r.version === card.version).at(-1)
        const review = card && !card.locked && ref
        const thumbnail = ref || candidate
        const canAdd = !multiple && !ref && item.status !== "ready" && item.status !== "conflict"
        const label = multiple && item.status !== "ready" ? "选择版本" : candidate ? "查看候选图" : review ? "检查并锁定" :
          ref && item.status !== "ready" ? "核对适用镜头" : states[item.status]
        return <div key={item.element_id} className="art-entry" data-status={item.status}>
          <button className="art-summary" onClick={() => open(item, review || candidate ? "review" : undefined)} disabled={disabled}>
            <span>
              {thumbnail && <img loading="lazy" alt="" src={referenceUrl(project.id, thumbnail.key)} />}
              <b>{item.name}</b><em>{label}</em>
            </span>
            <small>{assetKinds[item.kind]} · {item.scene_indexes.length ?
              "第 " + item.scene_indexes.join("、") + " 镜" : "未分配镜头"}</small>
            {item.conflicts.length > 0 ? <small>请指定第 {item.conflicts.join("、")} 镜的素材</small> :
              candidate ? <small>{candidate.view} · 尚未采用</small> :
              review ? <small>草稿已存 {card.references.length} 张图</small> :
              ref && item.status !== "ready" ? <small>已有图片，请核对这张卡的适用范围</small> :
              multiple && item.status !== "ready" ? <small>先选版本，再添加参考图</small> :
              canAdd && item.kind === "role" ? <small>可用脸型、服装、体型生成三视图</small> :
              item.suggested_views.length > 0 && <small>建议补{item.suggested_views.join("、")}</small>}
          </button>
          {!multiple && project.artwork_parts && <button className="art-guide-link" disabled={disabled}
            aria-label={item.name + " 生图参考"} onClick={() => open(item, "guides")}>
            <ImagePlus size={14} />
            {guides?.length ? "生图参考 · " + guides.length + " 张" : "添加生图参考"}
          </button>}
          {canAdd && <div className="art-methods">
            <button disabled={disabled} aria-label={item.name + " AI 生图"} onClick={() => open(item, "preview")}>
              <Sparkles size={13} />AI 生图
            </button>
            <button disabled={disabled} aria-label={item.name + " 手动上传"}
              onClick={() => choosePictures((files) => open(item, files))}>
              <Upload size={13} />手动上传
            </button>
          </div>}
        </div>
      })}
    </div>
  )
}

export function ImportAssets({ project, projects, disabled, done, close }: {
  project: Project
  projects: Catalog["projects"]
  disabled: boolean
  done: (project: Project, card: AssetCard) => void
  close: () => void
}) {
  const others = projects.filter((p) => p.id !== project.id)
  const [source, setSource] = useState(others[0]?.id || "")
  const [search, setSearch] = useState("")
  const [ids, select] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const { data, isLoading, error: loadError, refetch } = useQuery({
    queryKey: ["studio-assets", source],
    enabled: !!source,
    queryFn: () => call<{ revision: number; cards: AssetCard[] }>("/projects/" + source + "/assets"),
    retry: false,
  })
  const results = data?.cards.filter((card) => cardMatches(card, search)) || []
  async function copy() {
    if (!data || !ids.length || saving || disabled) return
    setSaving(true)
    try {
      const next = await call<Project>("/projects/" + project.id + "/assets/copy", {
        revision: project.revision, source, source_revision: data.revision, card_ids: ids,
      })
      done(next, next.assets[project.assets.length])
    } catch (e) {
      setError(e instanceof Error ? e.message : "导入失败")
      select([])
      void refetch()
    } finally {
      setSaving(false)
    }
  }
  return (
    <fieldset className="art-edit" disabled={saving}>
      <b>从其他项目复制已锁定的素材</b>
      <small>基准图一起复制，两边可以独立修改。新卡按入画要素自动匹配，风格卡以草稿保存。</small>
      <label className="vs-field">来源项目
        <select value={source} onChange={(e) => {
          setSource(e.target.value)
          select([])
          setSearch("")
          setError("")
        }}>
          {others.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <input className="art-search" placeholder="搜索名称、别名、造型或类型" value={search}
        onChange={(e) => setSearch(e.target.value)} />
      <div className="art-import">
        {results.map((card) => (
          <button key={card.id} className="art-row" aria-pressed={ids.includes(card.id)}
            onClick={() => select(ids.includes(card.id) ? ids.filter((id) => id !== card.id) : [...ids, card.id])}>
            <AssetName projectId={source} card={card} />
          </button>
        ))}
      </div>
      {!results.length && !loadError && <small>{isLoading ? "正在读取素材…" : "没有匹配的锁定素材。"}</small>}
      {(error || loadError) && <p className="vs-error" role="alert">{error || loadError?.message}</p>}
      <div className="vs-foot">
        <button className="vs-secondary" onClick={close}>取消导入</button>
        <span className="vs-spacer" />
        <button className="vs-primary" disabled={!ids.length || disabled} onClick={copy}>复制 {ids.length} 项</button>
      </div>
    </fieldset>
  )
}
