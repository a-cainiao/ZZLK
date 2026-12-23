import { useState } from "react"
import { Check, RotateCcw } from "lucide-react"
import { call, type MediaDecision, type Project } from "./client"

type Props = {
  project: Project
  target: "voiceover" | "generate_ref_images" | "video_generation" | "video_integration"
  id: number
  disabled: boolean
  saved?: MediaDecision
  update: (project: Project) => void
}
const names = {voiceover:"旁白", generate_ref_images:"参考帧", video_generation:"片段", video_integration:"成片"}

export function MediaReview({ project, target, id, saved, disabled, update }: Props) {
  const [note, write] = useState("")
  const [working, wait] = useState(false)
  const [error, fail] = useState("")
  const busy = disabled || working
  const changed = target === "video_generation" && project.review.outdated_reviews?.includes(id)
  const ranges = target === "video_generation" ? project.review.review_ranges?.[id] : undefined
  if (!project.valid[target]?.includes(id)) return null
  async function submit(verdict: MediaDecision["verdict"]) {
    wait(true)
    fail("")
    try {
      update(await call<Project>("/projects/" + project.id + "/review",
        {revision:project.revision,target,scene_index:id,verdict,note:note.trim()}))
      write("")
    } catch(e) {fail(e instanceof Error ? e.message : "没有保存验收意见")}
    finally {wait(false)}
  }
  return <details className="pr-review">
    <summary>{names[target]}验收 · {changed ? "剪辑变更，待重审" : saved?.verdict === "approved" ? "已确认" : saved?.verdict === "rejected" ? "已退回" : "待人工复核"}</summary>
    {changed && <p className="pr-warning">剪辑包含上次未确认的画面。请在播放器中核对本次使用的全部区间。</p>}
    {ranges && <small>本次审片覆盖原片 {ranges.map(([a, b]) => a + "–" + b + " 秒").join("、")}</small>}
    {saved?.ranges && <small>上次审片范围 {saved.ranges.map(([a, b]) => a + "–" + b + " 秒").join("、")}</small>}
    {saved && <p>v{saved.revision} · {saved.note || "已记录"} {saved.sha256 && " · SHA-256 " + saved.sha256.slice(0,12)}</p>}
    {target === "voiceover" && <small>定版后导出直接使用该 WAV。文案变更或文件缺失需要重新确认。</small>}
    <label className="vs-field">验收意见
      <input value={note} maxLength={500} onChange={e => write(e.target.value)} placeholder="退回时请填写原因"/>
    </label>
    <div className="pr-row">
      <button className="vs-secondary" disabled={busy} onClick={() => submit("approved")}>
        <Check size={14}/>{target === "voiceover" ? "确认定版" : "人工通过"}
      </button>
      <button className="vs-secondary" disabled={busy || !note.trim()} onClick={() => submit("rejected")}>退回</button>
      {saved && <button className="vs-secondary" disabled={busy} onClick={() => submit("clear")}><RotateCcw size={14}/>撤销验收</button>}
    </div>
    {error && <div className="vs-error" role="alert">{error}</div>}
  </details>
}
