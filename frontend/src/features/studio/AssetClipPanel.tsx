import { useState } from "react"
import { Film, LoaderCircle } from "lucide-react"
import { apiBase, call, referenceUrl, type ClipPreview, type ImportCandidates, type Project, type VideoCatalog, type VideoChoice } from "./client"
import { VideoPicker, configuredChoice, displaySize, money } from "./VideoControls"
import { ClipPlayer } from "./VideoTakes"
import { CandidateImport, ClipAdoption } from "./MaterialChoices"
import { AssetBudget } from "./AssetBudget"

type Props = {
  project: Project
  modelsRevision: string
  catalog?: VideoCatalog
  choice: VideoChoice | null
  change: (value: VideoChoice | null) => void
  budget?: number | null
  ids: string[]
  action: string
  duration: number
  choose: (duration: number) => void
  disabled: boolean
  invalidSelection: boolean
  update: (state: Project) => void
  onImport: ImportCandidates
  match: () => void
}

export function AssetClipPanel({ project, modelsRevision, ids, action, duration, choose, disabled, invalidSelection,
  update, catalog, choice, change, budget, onImport, match }: Props) {
  const [pending, wait] = useState(false)
  const [error, fail] = useState("")
  const [estimate, show] = useState<ClipPreview>()
  const effective = catalog && (choice || configuredChoice(catalog, project.settings))
  const path = "/projects/" + project.id
  const job = project.artwork?.kind === "clip" && project.artwork
  const data = { revision: project.revision, card_ids: ids, action: action.trim(), duration,
    ...(catalog && { video_choice: choice, video_budget_fen: budget }) }
  const matches = (preview: ClipPreview) => !catalog || (preview.model === (effective?.model || catalog.default_model)
    && preview.resolution === effective?.resolution && preview.video_choice?.model === choice?.model
    && preview.video_choice?.resolution === choice?.resolution)
  const active = estimate && estimate.revision === data.revision && estimate.action === data.action &&
    estimate.duration === duration && estimate.models_revision === modelsRevision && matches(estimate) &&
    estimate.card_ids.join() === ids.join() ? estimate : null
  const blocked = pending || disabled || invalidSelection || !action.trim() || !ids.length
  async function request(pay: boolean) {
    if (blocked || (pay && !active?.confirmation)) return
    fail("")
    wait(true)
    show(undefined)
    try {
      if (pay) {
        update(await call<Project>(path + "/asset-video/run", data, active?.confirmation, modelsRevision))
      } else {
        const result = await call<ClipPreview>(path + "/asset-video/preview", data, undefined, modelsRevision)
        if (result.images !== 0 || result.videos !== 1 || result.card_ids.join() !== ids.join() ||
          result.action !== data.action || result.duration !== duration || result.revision !== project.revision ||
          result.models_revision !== modelsRevision || !matches(result)) throw new Error("范围或模型已变化，请刷新并重新预览。")
        show(result)
      }
    } catch (e) {
      fail(e instanceof Error ? e.message : "短片任务失败，请核对任务记录。")
    } finally {
      wait(false)
    }
  }
  return (
    <>
      <label className="vs-field">短片时长
        <select value={duration} onChange={(e) => choose(Number(e.target.value))} disabled={pending}>
          {Array.from({ length: 12 }, (_, i) => <option value={4 + i} key={i}>{4 + i} 秒</option>)}
        </select>
      </label>
      {catalog && effective && <div className="vc-clip-settings">
        <VideoPicker catalog={catalog} label="短片" value={effective} ratio={project.settings.ratio} disabled={disabled || pending}
          onChange={(v) => { change(v); show(undefined) }} />
        {budget != null && <small>本次指令预算 {money(budget)}，同时受工作台上限约束。</small>}
        {choice && <button className="vc-link" disabled={pending} onClick={() => { change(null); show(undefined) }}>恢复项目默认</button>}
      </div>}
      <small>跳过剧本和首帧，直接使用所连基准图。生成独立短片，保留当前制作流程。</small>
      <button className="vs-primary" disabled={blocked} onClick={() => request(false)}>
        {pending ? <LoaderCircle size={16} className="animate-spin" /> : <Film size={16} />}预览短片方案
      </button>
      {active && <section className="ac-clip">
        <strong>输入 {active.references.length} 张图 · 输出 1 段视频</strong>
        <small>{active.ratio} · {duration} 秒 · {displaySize(active.resolution)} · {active.mute ? "静音" : "模型原声"}</small>
        <small>{active.model}</small>
        {active.estimate && <div className="vc-heading"><strong>视频预估 {money(active.estimate.estimated_fen)}</strong>
          {active.budget_fen != null && <small>预算 {money(active.budget_fen)}</small>}</div>}
        <AssetBudget kind="videos" budget={active.task_budget} armed={project.auto_delivery?.enabled}/>
        <div className="ac-thumbs">
          {active.references.map((key, i) =>
            <a key={key} href={referenceUrl(project.id, key)} target="_blank" rel="noreferrer">
              <img alt={"图片" + (i + 1)} src={referenceUrl(project.id, key)} />图 {i + 1}
            </a>)}
        </div>
        {active.items.map((item) => <small key={item.id}>
          {item.name} v{item.version} · {item.images.join("、") || "仅文字"}
        </small>)}
        {active.errors.map((message) => <p className="ms-caution" key={message}>{message}</p>)}
        <details><summary>查看完整提示词</summary><p>{active.prompt}</p></details>
        {!!active.confirmation && !active.errors.length && <>
          <small>将向方舟发送上述提示词和输入图，可能计费。请使用符合模型要求的素材，勿直接上传含真人面孔的图片。</small>
          <button className="vs-primary" disabled={blocked} onClick={() => request(true)}>确认付费生成 1 段视频</button>
        </>}
      </section>}
      {error && <div className="vs-error" role="alert">{error}</div>}
      {job && <p role="status" className={job.status === "failed" ? "vs-error" : ""}>{job.detail}</p>}
      <CandidateImport key={ids.join()} ids={ids} disabled={disabled || pending} ratio={project.settings.ratio} onImport={onImport}/>
      {!!project.asset_clips?.length && (!project.outputs.storyboard || !!project.valid.storyboard?.length) &&
        <button className="vs-secondary" disabled={disabled || pending} onClick={match}>
          {project.outputs.storyboard ? "批量匹配候选短片" : "用候选短片建分镜"}
        </button>}
      {!!project.asset_clips?.length &&
        <details open className="ac-clips"><summary>已保存短片 · {project.asset_clips.length}</summary>
          {[...project.asset_clips].reverse().map((clip, index) => {
            const url = apiBase + path + "/media/" + clip.video_url.replace("studio-clip://", "")
            return <div key={clip.clip_id || index}>
              <ClipPlayer key={url} project={project.id} label="素材短片" url={clip.video_url} uhd={clip.resolution === "4k"} />
              <small>候选 {project.asset_clips!.length - index} · {clip.items.map((c) => c.name + " v" + c.version).join("、") || "未标记素材"} · {+clip.duration.toFixed(3)} 秒</small>
              {clip.source === "local" ? <small>本地导入 · {clip.size} · {clip.mute ? "无原声" : "有原声"}</small> :
                <small>{clip.model} · {displaySize(clip.resolution)}{clip.estimate && " · 约 " + money(clip.usage_fen ?? clip.estimate.estimated_fen)}</small>}
              <p>{clip.action}</p><a href={url} download>下载短片</a>
              {clip.clip_id && <ClipAdoption project={project} clipId={clip.clip_id} disabled={disabled || pending} update={update} />}
            </div>
          })}
        </details>}
    </>
  )
}
