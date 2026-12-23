import { ScanLine } from "lucide-react"
import { referenceUrl } from "./client"
import type { FrameMode, FrameOverrides, FrameStrategy, Plan, Preview, ShotInputs } from "./client"
import "./frame-strategy.css"

export const frameLabels = {
  auto: "按镜头自动判断",
  first_frame_only: "仅首帧",
  first_last_frame: "首尾帧",
}

export function StrategyOptions({ auto }: { auto: boolean }) {
  return (
    <>
      {auto && <option value="auto">按镜头自动判断</option>}
      <option value="first_frame_only">仅首帧 · 每镜 1 张</option>
      <option value="first_last_frame">首尾帧 · 每镜 2 张</option>
    </>
  )
}

export function frameOverride(overrides: FrameOverrides | undefined, scene: number, value: string) {
  const next = { ...overrides }
  if (!value) delete next[scene]
  else next[scene] = value as FrameMode
  return next
}

export function InputImages({ row, projectId }: { row: ShotInputs; projectId: string }) {
  if (!row.reference_inputs?.length) return null
  return <span className="fp-references">
    {row.reference_inputs.map(({ key, labels }) => (
      <a key={key} href={referenceUrl(projectId, key)} target="_blank" rel="noreferrer">
        <img src={referenceUrl(projectId, key)} loading="lazy" alt="" />
        {labels.join("、")}
      </a>
    ))}
  </span>
}

function FrameAssets({ row, projectId }: { row: ShotInputs; projectId: string }) {
  if (!row.binding_state) return null
  if (row.binding_state === "pending") return <small>分镜尚未确定，要素将在素材绑定时确认</small>
  if (row.binding_state === "missing") return <small className="fp-warning">还需运行素材绑定</small>
  return (
    <>
      <small className={row.asset_names?.length ? "fp-assets" : "fp-warning"}>
        {row.asset_names?.length
          ? (row.binding_state === "ready" ? "已绑定" : "将绑定") + " · " + row.asset_names.join("、")
          : "未关联要素，仅使用画面文字"}
        {!!row.reference_count && " · 已有基准图 " + row.reference_count + " 张"}
      </small>
      <InputImages row={row} projectId={projectId} />
      {!!row.text_only?.length && <small className="fp-warning">仅文字设定 · {row.text_only.join("、")}</small>}
      {!!row.missing_elements?.length && (
        <small className="fp-warning">画面提到但未绑定 · {row.missing_elements.join("、")}，请核对是否入画</small>
      )}
    </>
  )
}

export function BindingPlan({ preview, projectId }: { preview: Preview; projectId: string }) {
  const rows = preview.binding_plan?.filter((r) => !preview.frame_plan?.[r.scene_index]?.binding_state)
  if (!rows?.length) return null
  if (preview.scopes.generate_ref_images?.length) {
    return <p className="vs-reply">第 {rows.map((r) => r.scene_index).join("、")} 镜仅更新素材绑定，不生成图片。</p>
  }
  return (
    <details className="frame-plan" open={rows.length <= 6}>
      <summary>本次素材绑定<span>{rows.length} 镜 · 使用已有素材</span></summary>
      <div className="fp-list">
        {rows.map((row) => <div key={row.scene_index}>
          <b>第 {row.scene_index} 镜</b>
          <span><FrameAssets row={row} projectId={projectId} /></span>
        </div>)}
      </div>
      <p>按当前分镜匹配角色造型和场景视角。绑定本身不生成图片。</p>
    </details>
  )
}

export function FramePlan({ preview, disabled, inspect, projectId }: {
  projectId: string
  preview: Preview
  disabled: boolean
  inspect: (plan: Plan) => void
}) {
  const { plan, frame_plan, scopes } = preview
  if (!frame_plan || !Object.keys(frame_plan).length) return null
  const settings = plan.settings
  const configure = plan.configure_frames
  const scoped = configure && plan.scene_indexes.length > 0
  const ids = new Set(scopes.generate_ref_images || [])
  const rows = Object.values(frame_plan)
  const total = rows.reduce((sum, row) => sum + row.count, 0)
  const pairs = rows.filter((row) => ids.has(row.scene_index) && row.count === 2).length
  const tails = rows.filter((row) => row.reuse_first_url).length
  const firsts = rows.filter((row) => ids.has(row.scene_index) && row.mode === "first_frame_only" && row.count === 1).length
  const gaps = rows.filter((row) => row.continuity_gaps?.length).length
  const summary = [firsts && "首帧 " + firsts + " 镜", pairs && "首尾帧 " + pairs + " 镜",
    tails && "补尾帧 " + tails + " 镜"].filter(Boolean).join(" · ")
  return (
    <details className="frame-plan" open={configure || preview.real_media || (ids.size > 0 && (rows.length <= 6 ||
      rows.some((r) => r.missing_elements?.length || r.continuity_gaps?.length || r.asset_names?.length === 0)))}>
      <summary>
        <ScanLine size={15} />
        {configure ? "参考帧设置" : ids.size ? "参考帧分配" : "片段输入"}
        <span>{configure ? (scoped ? "所选 " : "全片 ") + rows.length + " 镜 · 计划 " + total + " 张"
          : ids.size ? summary || "请检查输入" : gaps ? gaps + " 镜需核对跨镜一致性" : "使用已有参考图"}</span>
      </summary>
      {!plan.tail_only && !plan.resume_id && !preview.retry_revision && <div className="fp-settings">
        <label>
          项目默认
          <select aria-label="预览参考图模式" value={settings.frame_mode} disabled={disabled || scoped} onChange={(e) => {
            inspect({ ...plan, settings: { ...settings, frame_mode: e.target.value as FrameStrategy } })
          }}>
            <StrategyOptions auto />
          </select>
        </label>
        {!scoped && !!Object.keys(settings.frame_overrides || {}).length && (
          <button disabled={disabled} onClick={() => inspect({ ...plan, settings: { ...settings, frame_overrides: {} } })}>
            清除单镜指定
          </button>
        )}
      </div>}
      <div className="fp-list">
        {rows.map((row) => (
          <div key={row.scene_index}>
            <b>第 {row.scene_index} 镜</b>
            <span>{row.reuse_first_url ? "只补尾帧" : frameLabels[row.mode]} · {configure || ids.has(row.scene_index) ? row.count + " 张" : "已有"}
              <small>{row.reason}</small>
              {row.recovered_from && row.reuse_first_url && <span className="fp-references">
                <a href={referenceUrl(projectId, row.reuse_first_url.replace("studio-reference://", ""))}
                  target="_blank" rel="noreferrer">
                  <img src={referenceUrl(projectId, row.reuse_first_url.replace("studio-reference://", ""))} alt="已核对的首帧"/>
                  查看沿用的首帧
                </a>
              </span>}
              <FrameAssets row={row} projectId={projectId} />
              {!!row.continuity_gaps?.length && (
                <small className="fp-warning">缺少跨镜共用的基准图 · {row.continuity_gaps.join("、")}</small>
              )}
            </span>
            {!plan.tail_only && !plan.resume_id && !preview.retry_revision && <select aria-label={"第 " + row.scene_index + " 镜参考帧"} disabled={disabled}
              value={settings.frame_overrides?.[row.scene_index] ?? ""}
              onChange={(e) => inspect({ ...plan, settings: { ...settings,
                frame_overrides: frameOverride(settings.frame_overrides, row.scene_index, e.target.value) } })}>
              <option value="">跟随项目</option>
              <option value="first_frame_only">仅首帧</option>
              <option value="first_last_frame">首尾帧</option>
            </select>}
          </div>
        ))}
      </div>
      {rows.some((r) => r.continuity_gaps?.length) && (
        <p>可在「镜头素材」选择一张已确认的图，设为跨镜基准。继续前请人工核对主体外观和数量。</p>
      )}
      <p>{configure ? "保存后用于后续制作，本次不出图。" : rows.some((r) => r.binding_state === "pending")
        ? "分镜待生成。自动模式本次只安排首帧，可在分镜设计后暂停，按镜头检查再继续。"
        : ids.size ? "要素用作画面描述，已有基准图只作输入，不计入新图张数。执行后保存帧设置。"
          : "本次只使用已有图片，不会追加生图。"}</p>
    </details>
  )
}
