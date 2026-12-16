import { useEffect, useRef, useState } from "react"
import { Check, FolderInput, ImagePlus, List, LockKeyhole, Plus, Sparkles, Trash2, Workflow, X } from "lucide-react"
import { assetKinds, call, referenceUrl, uploadImage, type AssetRequirement, type CardData, type Catalog, type DesignGuide, type Project } from "./client"
import { AssetChecklist, AssetName, cardMatches, ImportAssets, type CardAction } from "./AssetList"
import { Artwork, defaultChoices, previewArtwork, views, type ArtworkPreview } from "./Artwork"
import { DesignGuides } from "./DesignGuides"
import "./library.css"

type CardForm = CardData & { guides: DesignGuide[] }
const empty: CardForm = {
  id: "",
  kind: "role",
  name: "",
  description: "",
  variations: "",
  look: "",
  aliases: [],
  match_mode: "auto",
  references: [],
  guides: [],
  scene_indexes: [],
  locked: true,
}

function editable({
  id,
  kind,
  name,
  description,
  variations = "",
  look,
  aliases = [],
  match_mode = "fixed",
  scene_indexes,
  references,
  locked,
}: CardData): CardData {
  return { id, kind, name, description, variations, look, aliases, match_mode, scene_indexes, references, locked }
}

function cardForm(project: Project, card: CardData): CardForm {
  return { ...editable(card), guides: project.artwork_guides?.[card.id] || [] }
}

function sameCard(a: CardData, b: CardData) {
  return JSON.stringify(editable(a)) === JSON.stringify(editable(b))
}

function fromElement(project: Project, item: AssetRequirement): CardForm {
  const found = project.assets.find((c) => c.id === (item.matched_ids[0] || item.card_ids[0]))
  if (found) return cardForm(project, found)
  const element = project.element_catalog?.find((e) => e.id === item.element_id)
  return { ...empty, kind: item.kind, name: item.name.slice(0, 70),
    aliases: element?.aliases || [], description: element?.description.slice(0, 1600) || "", locked: false }
}

async function uploadReferences(project: string, card: CardData, files: File[]) {
  if (files.length + card.references.length > 6) throw new Error("每张卡最多 6 张图，请减少所选文件。")
  if (files.some((file) => !file.size || file.size > 12 * 1024 * 1024 || !/\.(?:jpe?g|webp|png)$/i.test(file.name)))
    throw new Error("请选择 PNG、JPEG 或 WebP 图片，单张不超过 12 MiB。")
  const references = [...card.references]
  const tags = [...views[card.kind], "正面", "侧面", "右侧面", "庭院", "书房", "卧室", "客厅"]
    .filter((tag) => tag !== "基准图").sort((a, b) => b.length - a.length)
  for (const file of files) {
    const key = await uploadImage(project, file)
    if (references.some((r) => r.key === key)) throw new Error("同一张图片只需添加一次，请重新选择。")
    const view = tags.find((tag) => file.name.includes(tag)) || "基准图"
    references.push({ key, view })
  }
  return references
}

export function ArtLibrary({
  project,
  modelsRevision,
  disabled,
  onUpdate,
  projects,
  initial,
  action,
  design,
  onCanvas,
  rebind,
}: {
  project: Project
  modelsRevision: string
  disabled: boolean
  onUpdate: (p: Project) => void
  projects: Catalog["projects"]
  initial?: AssetRequirement
  action?: CardAction
  design?: ArtworkPreview
  onCanvas: (id?: string) => void
  rebind: (ids: number[]) => void
}) {
  const cards = project.assets ?? []
  const requirements = project.asset_plan || []
  const missing = requirements.filter((row) => row.status === "missing")
  const [form, setForm] = useState<CardForm>(() => initial ? fromElement(project, initial) :
    cardForm(project, cards.find((c) => c.id === design?.card_id) || cards[0] || empty))
  const [choices, setChoices] = useState(() => defaultChoices(form.kind, design))
  const [expanded, expand] = useState(action === "guides")
  const [uploading, setUploading] = useState(false)
  const [aliases, setAliases] = useState(form.aliases?.join("、") || "")
  const [linkedName, keepName] = useState(initial?.name)
  const [prepared, prepare] = useState(design)
  const [message, notify] = useState("")
  const [search, setSearch] = useState("")
  const [importing, setImporting] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState("")
  const [waiting, wait] = useState(false)
  const [confirm, ask] = useState(false)
  const previous = cards.find((c) => c.id === form.id)
  const newLook = !form.id && form.kind === "role" && cards.some((c) => c.kind === "role" && c.name === form.name.trim())
  const cardUnchanged = !!previous && sameCard(form, previous)
  const guidesChanged = JSON.stringify(form.guides) !== JSON.stringify(project.artwork_guides?.[form.id] || [])
  const unchanged = cardUnchanged && !guidesChanged
  const busy = disabled || waiting || uploading
  const count = project.settings.scene_count
  const shots = Array.from({ length: count }, (_, i) => i + 1)
  const active = form.scene_indexes
  const auto = form.match_mode === "auto"
  const matches = requirements.filter((row) => row.card_ids.includes(form.id))
  const matched = project.shot_design?.filter((shot) => shot.asset_ids?.includes(form.id)).map((shot) => shot.scene_index) || []
  const stale = project.valid.storyboard?.filter((i) => !project.valid.asset_binding?.includes(i)) || []
  const filtered = cards.filter((card) => cardMatches(card, search))
  const checklist = useRef<HTMLDivElement>(null)
  const editor = useRef<HTMLFieldSetElement>(null)
  const images = useRef<HTMLDivElement>(null)
  const guidePanel = useRef<HTMLDivElement>(null)
  const warning = useRef<HTMLDivElement>(null)
  const started = useRef(false)
  useEffect(() => {
    // An explicit inspector action is consumed once, including under React Strict Mode.
    if (started.current || !initial || !action) return
    started.current = true
    void openItem(initial, action)
  }, [])
  useEffect(() => {
    if (error && !waiting) warning.current?.scrollIntoView({ block: "nearest" })
  }, [error, waiting])
  useEffect(() => {
    if (message && !waiting) images.current?.scrollIntoView({ block: "start" })
  }, [message, waiting])
  function change(update: Partial<CardForm>) {
    setForm({ ...form, ...update })
    prepare(undefined)
    notify("")
    setError("")
    setSaved(false)
    ask(false)
  }
  function pick(card: CardData, sourceName?: string, source = project) {
    change(cardForm(source, card))
    setChoices(defaultChoices(card.kind))
    expand(false)
    keepName(sourceName)
    setAliases(card.aliases?.join("、") || "")
    setImporting(false)
    if (editor.current) editor.current.scrollTop = 0
  }
  function didSave(state: Project, card: CardData) {
    onUpdate(state)
    setSearch("")
    pick(card, undefined, state)
    setSaved(true)
  }
  async function collect() {
    wait(true)
    try {
      const state = await call<Project>("/projects/" + project.id + "/assets/collect", {
        revision: project.revision,
        element_ids: missing.map((item) => item.element_id),
      })
      didSave(state, state.assets[cards.length])
    } catch (e) {
      setError(e instanceof Error ? e.message : "收录失败")
    } finally {
      wait(false)
    }
  }
  async function storeCard(card: CardForm, remove = false) {
    const { guides, ...data } = card
    const state = await call<Project>("/projects/" + project.id + "/assets", {
      card: data, revision: project.revision, remove,
      ...(!remove && (guides.length || project.artwork_guides?.[card.id]) ? { guides } : {}),
    })
    const stored = remove ? state.assets[0] : state.assets.find((c) => c.id === card.id) || state.assets[state.assets.length - 1]
    didSave(state, stored || empty)
    return { state, stored }
  }
  function showGuides() {
    expand(true)
    requestAnimationFrame(() => guidePanel.current?.scrollIntoView({ block: "start" }))
  }
  async function save(remove = false, card = form) {
    wait(true)
    setError("")
    try {
      await storeCard(card, remove)
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败")
    } finally {
      wait(false)
    }
  }
  async function openItem(item: AssetRequirement, method?: CardAction) {
    if (busy) return
    const target = fromElement(project, item)
    const current = target.id ? form.id === target.id : !form.id && linkedName === item.name && form.kind === item.kind
    if (!method || item.card_ids.length > 1 || item.status === "conflict") {
      pick(target, item.name)
      return
    }
    const card = current ? form : target
    if (!current) pick(card, item.name)
    if (method === "guides") {
      showGuides()
      return
    }
    if (method === "review") {
      requestAnimationFrame(() => images.current?.scrollIntoView({ block: "start" }))
      return
    }
    if (item.name.length > 70 && !card.id) {
      setError("名称较长，请精简并保存素材，再制作基准图。")
      return
    }
    await makeReference(card, method, true)
  }
  async function makeReference(card: CardForm, method: "preview" | File[], fromChecklist = false) {
    if (busy) return
    wait(true)
    setError("")
    prepare(undefined)
    notify("")
    try {
      const existing = cards.find((c) => c.id === card.id)
      if (method === "preview") {
        const changed = !existing || !sameCard(existing, card)
        if (changed && (existing?.locked || card.locked)) {
          throw new Error("请先保存当前修改，再预览生图方案。")
        }
        const options = card === form ? choices : defaultChoices(card.kind)
        const { state, stored } = changed || (card === form && guidesChanged) ? await storeCard(card)
          : { state: project, stored: existing }
        setChoices(options)
        prepare(await previewArtwork(state, stored, modelsRevision, options))
      } else {
        const references = await uploadReferences(project.id, card, method)
        if (!fromChecklist || existing?.locked || card.locked) {
          change({ ...card, references })
          notify(existing?.locked ? "图片已上传。核对视角后保存新版本，原有绑定在保存前保持不变。" :
            "核对图片视角后，请保存素材。")
        } else {
          await storeCard({ ...card, references, locked: false })
          notify("图片已保存到草稿。核对视角后，保存并锁定即可用于素材绑定。")
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "基准图准备失败")
    } finally {
      wait(false)
    }
  }
  return (
    <div className="art-library">
      <aside>
        <div className="art-actions">
          <button className="art-new" disabled={waiting || uploading} onClick={() => pick(empty)}>
            <Plus size={15} />新建素材卡
          </button>
          {!!requirements.length && <button onClick={() => checklist.current?.scrollIntoView({ block: "start" })}>
            <List size={15} />剧本清单
          </button>}
          {projects.some((p) => p.id !== project.id) &&
            <button title="从其他项目导入" aria-label="从其他项目导入" disabled={busy} onClick={() => setImporting(true)}>
              <FolderInput size={16} />
            </button>}
        </div>
        <input className="art-search" placeholder="搜索名称、别名或类型" value={search} onChange={(e) => setSearch(e.target.value)} />
        {!!stale.length && <button className="art-new art-rebind" disabled={busy} onClick={() => rebind(stale)}>
          预览更新 {stale.length} 镜绑定
        </button>}
        <b>项目素材 · {cards.length}</b>
        {filtered.map((card) =>
          <button key={card.id} className="art-row" disabled={waiting || uploading}
            aria-pressed={!importing && card.id === form.id} onClick={() => pick(card)}>
            <AssetName projectId={project.id} card={card} />
          </button>)}
        {!filtered.length && <p>{search ? "没有匹配项" : "可先设置主要角色与常驻场景，或从剧本清单收录。"}</p>}
        {!!requirements.length && <div className="art-extracted" ref={checklist}>
          <b>剧本清单 · {requirements.length}</b>
          {!!missing.length && <>
            <button disabled={busy || importing || cards.length + missing.length > 80} onClick={collect}>
              <Plus size={14} />收录 {missing.length} 项缺失素材
            </button>
            <small>仅新建草稿，不生成图片。{cards.length + missing.length > 80 && "超过 80 项，请逐个添加。"}</small>
          </>}
          <AssetChecklist project={project} open={openItem} disabled={busy || importing} />
        </div>}
        <button className="art-new" disabled={waiting || uploading} onClick={() => onCanvas()}><Workflow size={15} />素材画布</button>
      </aside>
      {importing ? <ImportAssets project={project} projects={projects} done={didSave}
        disabled={busy} close={() => setImporting(false)} /> :
      <fieldset className="art-edit" disabled={busy} ref={editor}>
        {linkedName && !form.id && <div className="art-intro">
          <b>从剧本建卡 · {linkedName}</b>
          <small>已带入剧本设定。可修改特征，选择生图或上传，也可只保存文字。</small>
        </div>}
        {linkedName && matches.some((r) => r.card_ids.length > 1) && <div className="art-intro">
          <b>选择「{linkedName}」的素材版本</b>
          <div className="art-kinds art-angles">
            {cards.filter((c) => matches.some((r) => r.name === linkedName && r.card_ids.includes(c.id))).map((c) =>
              <button key={c.id} aria-pressed={form.id === c.id} onClick={() => pick(c, linkedName)}>
                {c.name} · {c.look || "默认设定"} · v{c.version}
              </button>)}
          </div>
        </div>}
        <div className="art-kinds">
          {Object.entries(assetKinds).map(([key, label]) => (
            <button
              key={key}
              aria-pressed={form.kind === key}
              disabled={!!form.id}
              onClick={() => {
                if (form.kind === key) return
                const kind = key as CardData["kind"]
                setChoices(defaultChoices(kind))
                change({ kind, look: "", match_mode: kind === "style" ? "fixed" : "auto", scene_indexes: [],
                  guides: form.guides.map((item) => ({ ...item, parts: ["整体"] })) })
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="vs-style-fields">
          <label className="vs-field">
            {assetKinds[form.kind]}名称
            <input
              value={form.name}
              maxLength={70}
              onChange={(e) => change({ name: e.target.value })}
              onBlur={() => {
                const name = previous?.name || linkedName
                if (!name || name.length > 70 || !(matches.length || linkedName) || !form.name.trim() ||
                  name === form.name.trim() || form.aliases?.includes(name) || (form.aliases?.length || 0) >= 12) return
                const values = [...(form.aliases || []), name]
                setAliases(values.join("、"))
                change({ aliases: values })
              }}
              placeholder={form.kind === "role" ? "例如 林禾" : "名称"}
            />
          </label>
          {form.kind === "role" && (
            <label className="vs-field">
              造型
              <input
                maxLength={200}
                value={form.look}
                onChange={(e) => change({ look: e.target.value })}
                placeholder="例如 月白色风衣、低马尾"
              />
            </label>
          )}
        </div>
        {newLook && <small>同名角色沿用原身份。填写新造型并保存草稿后，可用原定妆图预览新三视图。原卡保持不变。</small>}
        <label className="vs-field">
          别名或称谓（用顿号分隔）
          <input value={aliases} maxLength={860}
            placeholder={form.kind === "role" ? "例如 男主、阿衡" : "例如 老宅、主角的家"}
            onChange={(e) => {
              setAliases(e.target.value)
              change({ aliases: e.target.value.split(/[，,、；;]/).map((s) => s.trim()).filter(Boolean) })
            }} />
        </label>
        <label className="vs-field">
          固定特征
          <textarea
            maxLength={1600}
            rows={3}
            value={form.description}
            onChange={(e) => change({ description: e.target.value })}
            placeholder="写明同一主体的数量、材质、比例、纹理等"
          />
        </label>
        <label className="vs-field">
          允许变化的特征（选填）
          <input
            maxLength={400}
            value={form.variations ?? ""}
            onChange={(e) => change({ variations: e.target.value })}
            placeholder="例如，按分镜改变叶片卷曲程度和水位"
          />
        </label>
        {project.artwork_parts && <div ref={guidePanel}>
          <DesignGuides key={form.id + form.kind + (form.id ? "" : linkedName || "")} project={project}
            name={form.name.trim()} kind={form.kind} guides={form.guides} expanded={expanded} expand={expand} uploading={setUploading}
            change={(guides) => change({ guides, ...(!form.id && !form.references.length ? { locked: false } : {}) })} />
          {guidesChanged && <div className="dg-save">
            <small>生图参考尚未保存。{cardUnchanged ? "只改参考不会影响现有镜头。" : "保存时会一起保存素材设定。"}</small>
            {((!previous?.locked && !form.locked) || cardUnchanged) && <button className="vs-primary"
              disabled={!form.name.trim() || busy} onClick={() => makeReference(form, "preview")}>
              <Sparkles size={14} />保存参考并预览
            </button>}
          </div>}
        </div>}
        <div ref={images}>
          <b>{form.name.trim() && form.name.trim() + " · "}镜头基准图</b>
          <small>PNG / JPG / WebP · 每张最多 12 MiB · 可多选，最多 6 张</small>
          {!!message && <p className="art-feedback" role="status">{message}</p>}
          <datalist id="art-reference-views">
            {views[form.kind].map((angle) => <option value={angle} key={angle} />)}
          </datalist>
          <div className="art-refs">
            {form.references.map((ref, i) => (
              <div key={ref.key}>
                <a href={referenceUrl(project.id, ref.key)} target="_blank" rel="noreferrer">
                  <img alt={ref.view} src={referenceUrl(project.id, ref.key)} />
                </a>
                <button
                  aria-label={"移除第" + (i + 1) + "张图"}
                  onClick={() => change({ references: form.references.filter((_, j) => i !== j) })}
                >
                  <X size={12} />
                </button>
                <input
                  aria-label="参考图角度"
                  list="art-reference-views"
                  value={ref.view}
                  maxLength={40}
                  onChange={(e) =>
                    change({
                      references: form.references.map((item, j) =>
                        j === i ? { ...item, view: e.target.value } : item
                      ),
                    })
                  }
                />
              </div>
            ))}
            {form.references.length < 6 && (
              <label>
                <ImagePlus size={19} />
                手动上传
                <input
                  type="file"
                  aria-label="添加基准图"
                  multiple
                  accept=".jpg,.jpeg,.png,.webp"
                  className="sr-only"
                  onChange={(e) => {
                    const files = Array.from(e.target.files || [])
                    e.target.value = ""
                    if (files.length) void makeReference(form, files)
                  }}
                />
              </label>
            )}
          </div>
          {!!form.references.length && <div className="art-approve">
            <small>{form.kind === "role" ? "可将图下方的视角标为「三视图」，或分别标注正面、侧面、背面。" :
              "可修改图下方的视角标签，便于分镜选图。"}</small>
            {!form.locked && <button className="vs-primary" disabled={busy || !form.name.trim()}
              onClick={() => save(false, { ...form, locked: true })}>
              <LockKeyhole size={14} />保存并锁定
            </button>}
          </div>}
          {waiting ? <small role="status">正在准备素材…</small> : unchanged && previous ? (
            <Artwork key={previous.id + "-" + previous.version} project={project} card={previous}
              initial={prepared?.card_id === previous.id && prepared.revision === project.revision ? prepared : undefined}
              choices={choices} setChoices={setChoices} editGuides={showGuides}
              modelsRevision={modelsRevision} onUpdate={onUpdate}
              adopt={(references) => {
                change({ references })
                notify("已选用候选图，请核对并保存素材。")
              }} />
          ) : guidesChanged ? null : !previous?.locked && !form.locked && form.name.trim() ? (
            <button className="vs-secondary art-preview-new" onClick={() => makeReference(form, "preview")}>
              <Sparkles size={15} />保存草稿并预览 AI 生图
            </button>
          ) : (
            <small>保存素材卡后，可以单独预览或制作 1 张候选基准图。</small>
          )}
        </div>
        <div>
          <b>适用镜头</b>
          <small>{auto ? (matched.length ? "关联第 " + matched.join("、") + " 镜" :
            matches.length ? "尚未选用此版本" : "等待同名或别名要素入画") :
            active.length ? "仅绑定已选镜头" : "所有镜头均会使用，包括空镜"}</small>
          <div className="art-kinds art-shots">
            {form.kind !== "style" &&
              <button aria-pressed={auto} onClick={() => change({ match_mode: "auto", scene_indexes: [] })}>
                按入画要素
              </button>}
            <button aria-pressed={!auto && !active.length}
              onClick={() => change({ match_mode: "fixed", scene_indexes: [] })}>全部</button>
            {shots.map((i) => (
              <button key={i} aria-pressed={active.includes(i)} onClick={() => {
                const next = active.includes(i) ? active.filter((n) => n !== i) : [...active, i].sort((a, b) => a - b)
                change({ match_mode: next.length || form.kind === "style" ? "fixed" : "auto", scene_indexes: next })
              }}>
                {String(i).padStart(2, "0")}
              </button>
            ))}
          </div>
          {matches.some((r) => r.status === "conflict") && <p className="ms-caution">
            多个版本符合条件。选择镜号将优先采用此卡，其余镜头仍按自动匹配处理。
          </p>}
        </div>
        <label className="art-lock">
          <input type="checkbox" checked={form.locked} onChange={(e) => change({ locked: e.target.checked })} />
          <LockKeyhole size={14} />
          锁定并用于制作
        </label>
        <small>锁定后，运行素材绑定时按所设范围复用此卡。没有图片时仅沿用文字特征。保存会使受影响的镜头绑定和下游结果待更新。</small>
        {error && (
          <div className="vs-error" role="alert" ref={warning}>
            {error}
          </div>
        )}
        <div className="vs-foot" data-save={form.locked && !unchanged && form.references.length > 0}>
          {previous && (
            <button className="art-remove" onClick={() => (confirm ? save(true) : ask(true))}>
              <Trash2 size={14} />
              {confirm ? "确认移除" : "移除素材"}
            </button>
          )}
          <span className="vs-spacer" />
          {unchanged && previous?.locked && previous.kind === "role" &&
            <button className="vs-secondary" onClick={() => pick({
              ...empty, name: previous.name, aliases: previous.aliases, locked: false,
            })}>新增造型</button>}
          {unchanged && previous?.locked && <button className="vs-secondary" onClick={() => onCanvas(form.id)}>
            放到画布
          </button>}
          {saved && <span role="status">已保存</span>}
          <button
            className="vs-primary"
            disabled={
              busy ||
              !form.name.trim() ||
              !!unchanged
            }
            onClick={() => save()}
          >
            <Check size={14} />
            {cardUnchanged && guidesChanged ? "保存生图参考" : previous ? "保存新版本" : "保存素材"}
          </button>
        </div>
      </fieldset>}
    </div>
  )
}
