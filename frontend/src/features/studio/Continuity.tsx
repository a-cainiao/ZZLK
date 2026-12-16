import { useState } from "react"
import { ArrowLeft, Check, Link2 } from "lucide-react"
import { call, referenceUrl, type Project } from "./client"
import { frameKey, ReferencePreview } from "./ReferencePreview"
import "./continuity.css"

type Props = {
  project: Project
  source: number
  disabled: boolean
  update: (p: Project) => void
  previewFrames: (ids: number[]) => void
  close: () => void
}

export function CompareFrames({ project }: { project: Project }) {
  const images = (project.outputs.generate_ref_images || []).flatMap((row) =>
    [row.first_frame_url, row.last_frame_url].flatMap((url, index) => {
      const key = frameKey(url)
      if (!key) return []
      return [{ id: row.scene_index, key, label: index ? "尾帧" : "首帧" }]
    })
  )
  if (new Set(images.map((i) => i.id)).size < 2) return null
  return (
    <details className="ct-compare">
      <summary>并排核对参考帧 · {images.length} 张</summary>
      <p>按镜头顺序核对主体外形、数量和相邻镜头的动作进度。点击图片放大。</p>
      <div>
        {images.map(({ id, key, label }) => (
          <div key={id + label}>
            <ReferencePreview projectId={project.id} imageKey={key} title={"对照 · 第 " + id + " 镜" + label} />
            {!project.valid.generate_ref_images?.includes(id) && <small>历史版本</small>}
            {project.assets.some((a) => a.locked && a.references.some((r) => r.key === key)) &&
              <small>已用作基准</small>}
          </div>
        ))}
      </div>
    </details>
  )
}

// Earlier extractions sometimes append the whole transformation to the stable traits.
// Split only clear sentence boundaries, preserving both parts for the user to edit.
function splitTraits(text: string) {
  const cut = text.search(/(?<=[。！？])\s*(?:随着|随后|接下来|之后|最终|经过|当.+?时)/)
  if (cut < 1 || text.length - cut > 400) return { description: text, variations: "" }
  return { description: text.slice(0, cut), variations: text.slice(cut).trim() }
}

export function Continuity({ project: p, source, disabled, update, previewFrames, close }: Props) {
  const designs = p.shot_design || []
  const elements = designs.find((s) => s.scene_index === source)?.elements || []
  const candidates = (p.element_catalog || []).filter((e) => elements.includes(e.id))
  const frames = p.outputs.generate_ref_images || []
  const origin = frames.find((s) => s.scene_index === source)
  const first = frameKey(origin?.first_frame_url)
  const last = frameKey(origin?.last_frame_url)
  const [frame, setFrame] = useState(first ? "first" : "last")
  const [subjects, setSubjects] = useState(() => candidates.map((e) => ({
    ...e, ...splitTraits(e.description), chosen: e.kind !== "scene" || candidates.length === 1,
  })))
  const [selection, select] = useState<number[] | null>(null)
  const [saved, setSaved] = useState<number[]>([])
  const [cardCount, setCardCount] = useState(0)
  const [error, fail] = useState("")
  const [waiting, wait] = useState(false)
  const busy = disabled || waiting
  const chosen = subjects.filter((s) => s.chosen)
  const targets = designs.filter((s) => s.scene_index !== source).map((shot) => {
    const id = shot.scene_index
    const shared = chosen.filter((e) => shot.elements.includes(e.id))
    const pinned = p.locks.generate_ref_images?.includes(id) || p.locks.video_generation?.includes(id)
    const duplicate = shared.some((e) => {
      const match = p.asset_plan?.find((row) => row.element_id === e.id)
      return p.assets.some((a) => a.locked && (match ? match.card_ids.includes(a.id) : e.name === a.name && e.kind === a.kind)
        && (!a.scene_indexes.length || a.scene_indexes.includes(id)))
    })
    const reason = pinned ? "结果已锁定" : !shared.length ? "无共同要素" : duplicate ? "已有同名锁定卡" : ""
    const image = frameKey(frames.find((f) => f.scene_index === id)?.first_frame_url)
    return { id, shared, reason, image }
  })
  const available = targets.filter((t) => !t.reason).map((t) => t.id)
  const active = available.filter((id) => (selection ?? available.slice(0, 1)).includes(id))
  const used = chosen.filter((e) => targets.some((t) => active.includes(t.id) && t.shared.includes(e)))
  function edit(id: string, changes: Partial<(typeof subjects)[number]>) {
    setSubjects(subjects.map((s) => s.id === id ? { ...s, ...changes } : s))
    fail("")
  }
  async function save() {
    if (!active.length || !used.length) return
    wait(true)
    fail("")
    try {
      const next = await call<Project>("/projects/" + p.id + "/continuity", {
        revision: p.revision, source_scene: source, frame, scene_indexes: active,
        subjects: used.map((e) => ({ element_id: e.id, description: e.description, variations: e.variations })),
      })
      update(next)
      setCardCount(used.length)
      setSaved(active)
    } catch (e) {
      fail(e instanceof Error ? e.message : "保存失败")
    } finally {
      wait(false)
    }
  }
  return (
    <div className="continuity">
      <div className="sm-head">
        <button className="ct-link" disabled={waiting} onClick={close}><ArrowLeft size={15} />返回镜头素材</button>
        <b>跨镜基准 · 第 {source} 镜{frame === "first" ? "首帧" : "尾帧"}</b>
      </div>
      {saved.length ? (
        <div className="ct-done">
          <p role="status">已保存 {cardCount} 张素材卡。
            第 {saved.join("、")} 镜待更新，来源镜保持不变。没有生成新图。</p>
          <p>先预览一个镜头，确认主体和数量后再批量处理。可在「素材库」调整基准和适用镜头。</p>
          <div className="vs-foot">
            <button className="vs-primary" disabled={busy} onClick={() => previewFrames([saved[0]])}>
              预览第 {saved[0]} 镜重绘
            </button>
            {saved.length > 1 && <button className="vs-secondary" disabled={busy} onClick={() => previewFrames(saved)}>
              预览全部 {saved.length} 镜重绘
            </button>}
          </div>
        </div>
      ) : (
        <fieldset disabled={busy} className="ct-form">
          <div className="ct-main">
            <div className="ct-photo">
              <ReferencePreview key={frame} imageKey={frame === "first" ? first : last} projectId={p.id}
                title={"第 " + source + " 镜" + (frame === "first" ? "首帧" : "尾帧")} />
              {first && last && <div className="ct-choices">
                <button aria-pressed={frame === "first"} onClick={() => setFrame("first")}>用首帧</button>
                <button aria-pressed={frame === "last"} onClick={() => setFrame("last")}>用尾帧</button>
              </div>}
            </div>
            <div className="ct-subjects">
              <b>只勾选这张图里看得清的主体</b>
              <p>请核对预填内容，固定数量、材质和辨识特征。把随剧情变化的内容放入「允许变化」，具体时刻按各镜起止状态确定。</p>
              {!subjects.length && <p>本镜没有关联要素。请在「分镜与时间线」核对，或在素材库手动建卡。</p>}
              {subjects.map((e) => (
                <div key={e.id} className="ct-subject">
                  <label><input type="checkbox" checked={e.chosen}
                    onChange={() => { edit(e.id, { chosen: !e.chosen }); select(null) }} /> {e.name}</label>
                  {e.chosen && <div className="ct-traits">
                    <label className="vs-field">固定特征
                      <textarea aria-label={e.name + "固定特征"} rows={3} maxLength={1600} value={e.description}
                        placeholder="主体数量、轮廓、材质和细节"
                        onChange={(event) => edit(e.id, { description: event.target.value })} />
                    </label>
                    <label className="vs-field">允许变化
                      <textarea aria-label={e.name + "允许变化"} rows={3} maxLength={400} value={e.variations}
                        placeholder="例如，姿态、湿润程度或所在位置"
                        onChange={(event) => edit(e.id, { variations: event.target.value })} />
                    </label>
                  </div>}
                </div>
              ))}
            </div>
          </div>
          <div className="sm-head">
            <b>应用到其他镜头 · 已选 {active.length} 镜</b>
            <button className="ct-link" disabled={!available.length} onClick={() =>
              select(active.length === available.length ? [] : available)}>
              {active.length === available.length && available.length ? "清空选择" : "全选可用镜头"}
            </button>
          </div>
          <div className="ct-targets">
            {targets.map(({ id, image, shared, reason }) => (
              <button key={id} disabled={!!reason} aria-label={"应用到第 " + id + " 镜"}
                aria-pressed={active.includes(id)} onClick={() => select(active.includes(id)
                  ? active.filter((i) => i !== id) : [...active, id])}>
                {image && <img alt="" src={referenceUrl(p.id, image)} loading="lazy" />}
                <span>第 {id} 镜{active.includes(id) && <Check size={14} />}
                  <small>{reason || shared.map((e) => e.name).join("、")}</small>
                </span>
              </button>
            ))}
          </div>
          <p>仅为各镜共同要素建卡。同图只输入一次。已有锁定卡请在「素材库」修改。</p>
          {!!active.length && <p className="ct-impact">保存将使第 {active.join("、")} 镜的旧绑定、参考帧、视频和后续合成过期，历史版本可恢复。来源镜不变，不会自动生图。</p>}
          {error && <div role="alert" className="vs-error">{error}</div>}
          <div className="vs-foot">
            <span>将新增 {used.length} 张锁定素材卡</span>
            <button className="vs-primary" disabled={!active.length || !used.length || busy} onClick={save}>
              <Link2 size={15} />保存跨镜基准
            </button>
          </div>
        </fieldset>
      )}
    </div>
  )
}
