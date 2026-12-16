import { useState } from "react"
import { ChevronDown, Images, ImagePlus, Upload, X } from "lucide-react"
import { choosePictures } from "./AssetList"
import { frameKey } from "./ReferencePreview"
import { referenceUrl, uploadImage, type CardData, type DesignGuide, type Project } from "./client"
import "./design-guides.css"

const hints = {
  role: "可分别指定脸型、服装和体型，合成同一个角色。",
  scene: "可分别参考建筑外观、空间布局和陈设。",
  object: "可分别参考形状、材质和数量比例。",
  style: "可分别参考配色、光影与构图。",
}
const examples: Record<string, string> = {
  脸型: "只取下颌线，眼睛沿用剧本设定",
  服装: "保留领口刺绣，去掉腰带",
  体型: "保留肩宽和腿长比例，忽略姿势",
  发型: "保留刘海和发髻，发色改为黑色",
  空间布局: "保留门窗位置，改为清晨光线",
  材质: "保留表面纹理，不改变主体形状",
  光影: "只取暖色高光，阴影偏蓝",
}

type Picture = { key: string; name: string; parts?: string[] }

function projectPictures(project: Project) {
  const pictures = new Map<string, Picture>()
  function add(key: string, name: string, parts?: string[]) {
    if (key && !pictures.has(key)) pictures.set(key, { key, name, parts })
  }
  const names = new Map<string, string>()
  for (const card of project.assets) {
    const name = card.name + (card.look ? " · " + card.look : "")
    names.set(card.id, name)
    for (const ref of card.references) add(ref.key, name + " · " + ref.view)
    for (const guide of project.artwork_guides?.[card.id] || [])
      add(guide.key, name + " · " + guide.parts.join("、"), guide.parts)
  }
  for (const r of project.artwork_candidates || []) {
    const name = names.get(r.card_id)
    if (name) add(r.key, name + " · 候选 " + r.view)
  }
  for (const shot of project.outputs.generate_ref_images || []) {
    add(frameKey(shot.first_frame_url), "第 " + shot.scene_index + " 镜 · 首帧")
    add(frameKey(shot.last_frame_url), "第 " + shot.scene_index + " 镜 · 尾帧")
  }
  return Array.from(pictures.values())
}

function guessParts(name: string, choices: string[]) {
  const tags: Record<string, RegExp> = {
    脸型: /脸型|五官|脸部|面部|人脸|正脸|face/i,
    服装: /服装|服饰|衣服|穿搭|衣着|上衣|裙子|outfit|clothing/i,
    体型: /体型|身材|身形|身高|体态|body/i,
    发型: /发型|发色|头发|hair/i,
  }
  return choices.filter((tag) => tag !== "整体" && (tags[tag]?.test(name) || name.includes(tag)))
}

function toggle(parts: string[], part: string) {
  if (part === "整体") return ["整体"]
  const next = parts.includes(part) ? parts.filter((v) => v !== part) : [...parts.filter((v) => v !== "整体"), part]
  return next.length ? next : ["整体"]
}

export function DesignGuides({ project, name, kind, guides, expanded, expand, change, uploading }: {
  project: Project
  name: string
  kind: CardData["kind"]
  guides: DesignGuide[]
  expanded: boolean
  expand: (value: boolean) => void
  change: (value: DesignGuide[]) => void
  uploading: (value: boolean) => void
}) {
  const [browsing, browse] = useState(false)
  const [search, setSearch] = useState("")
  const [error, fail] = useState("")
  const [loading, setLoading] = useState(false)
  const choices = project.artwork_parts?.[kind] || []
  if (!choices.length) return null
  const pictures = expanded && browsing ? projectPictures(project).filter(
    (item) => item.name.toLowerCase().includes(search.trim().toLowerCase())) : []

  function add(items: Picture[]) {
    const keys = new Set(guides.map((g) => g.key))
    const next = [...guides]
    for (const item of items) {
      if (keys.has(item.key)) continue
      keys.add(item.key)
      const parts = item.parts?.filter((p) => choices.includes(p)) ?? guessParts(item.name, choices)
      next.push({ key: item.key, parts: parts.length ? parts : ["整体"], note: "" })
    }
    if (next.length > 14) return fail("生图参考最多保存 14 张。实际输入张数取决于所选图片模型。")
    if (next.length === guides.length) return fail("图片已在列表中。同一张图可以勾选多个用途。")
    fail("")
    change(next)
  }

  async function upload(files: File[]) {
    if (files.length + guides.length > 14) return fail("生图参考最多保存 14 张。请减少所选文件。")
    if (files.some((f) => !f.size || f.size > 12 * 1024 * 1024 || !/\.(png|jpe?g|webp)$/i.test(f.name)))
      return fail("请选择 PNG、JPEG 或 WebP 图片，每张不超过 12 MiB。")
    uploading(true)
    setLoading(true)
    fail("")
    try {
      const items = []
      for (const file of files) items.push({ name: file.name, key: await uploadImage(project.id, file) })
      add(items)
    } catch (e) {
      fail(e instanceof Error ? e.message : "上传失败，请重新选择")
    } finally {
      uploading(false)
      setLoading(false)
    }
  }

  function edit(index: number, update?: Partial<DesignGuide>) {
    fail("")
    change(update ? guides.map((g, i) => i === index ? { ...g, ...update } : g) : guides.filter((_, i) => i !== index))
  }

  return (
    <section className="design-guides">
      <button className="dg-heading" aria-expanded={expanded} onClick={() => expand(!expanded)}>
        <ImagePlus size={16} />
        <b>{name && name + " · "}生图参考{guides.length > 0 && " · " + guides.length + " 张"}</b>
        <span>{expanded ? "收起" : guides.length ? "编辑" : "添加"}</span>
        <ChevronDown size={14} />
      </button>
      {!expanded && !!guides.length && <div className="dg-strip">
        {guides.map((g) => <img key={g.key} src={referenceUrl(project.id, g.key)} alt={g.parts.join("、")} />)}
        <small>{Array.from(new Set(guides.flatMap((g) => g.parts))).join(" · ")}</small>
      </div>}
      {expanded && <>
        <p>{hints[kind]}这些图只用于设计，不自动绑定镜头。</p>
        <div className="dg-actions">
          <button onClick={() => choosePictures(upload)}><Upload size={14} />上传参考图</button>
          <button aria-expanded={browsing} onClick={() => browse(!browsing)}><Images size={14} />从项目选图</button>
        </div>
        {browsing && <div className="dg-browser">
          <input className="art-search" aria-label="搜索项目图片" placeholder="按名称、用途或镜号搜索"
            value={search} onChange={(e) => setSearch(e.target.value)} />
          <div>
            {pictures.map((p) => <button key={p.key} disabled={guides.some((g) => g.key === p.key)}
              onClick={() => add([p])}>
              <img loading="lazy" alt="" src={referenceUrl(project.id, p.key)} />
              <span>{p.name}</span>
            </button>)}
          </div>
          {!pictures.length && <small>{search ? "没有匹配的图片。" : "当前项目暂无可选图片。可先上传本地参考图。"}</small>}
        </div>}
        {loading && <small role="status">正在上传到当前项目…</small>}
        {error && <p role="alert" className="vs-error">{error}</p>}
        {guides.length ? <small>每张图可多选用途。请核对建议的标签，点缩略图查看原图。</small> :
          <small>支持多选 PNG、JPEG、WebP，每张最多 12 MiB。</small>}
        {guides.map((g, i) => <div key={g.key} className="dg-row" role="group" aria-label={"参考图 " + (i + 1)}>
          <a target="_blank" rel="noreferrer" href={referenceUrl(project.id, g.key)}>
            <img src={referenceUrl(project.id, g.key)} alt={"生图参考 " + (i + 1)} />
            <span>图 {i + 1}</span>
          </a>
          <div className="dg-fields">
            <div className="dg-parts">
              {choices.map((part) => <button key={part} aria-pressed={g.parts.includes(part)}
                onClick={() => edit(i, { parts: toggle(g.parts, part) })}>{part}</button>)}
            </div>
            <input value={g.note} onChange={(e) => edit(i, { note: e.target.value })} maxLength={200}
              aria-label={"参考图 " + (i + 1) + " 补充要求"} placeholder={examples[g.parts[0]] ?
                "选填，例如" + examples[g.parts[0]] : "选填，说明要保留或忽略的细节"} />
          </div>
          <button className="dg-remove" aria-label={"移除生图参考 " + (i + 1)} onClick={() => edit(i)}>
            <X size={15} />
          </button>
        </div>)}
      </>}
    </section>
  )
}
