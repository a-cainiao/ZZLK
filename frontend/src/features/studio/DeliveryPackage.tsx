import { useState } from "react"
import { CheckCircle2, CircleAlert, CircleX, Download, FileCheck2, FileVideo, LoaderCircle, RefreshCw } from "lucide-react"
import { apiBase, fileSize, type DeliveryCheck, type Project } from "./client"
import "./delivery-package.css"

const labels = {movie:"成片", timeline:"时间线", subtitles:"字幕", archive:"归档", review:"验收"}
const statuses = {passed:"通过", warning:"提醒", failed:"未通过"}
const icons = {passed:CheckCircle2, warning:CircleAlert, failed:CircleX}

type Props = {
  project: Project
  report: DeliveryCheck
  disabled: boolean
  recheck: () => void
  review: () => void
  files: () => void
  edit: () => void
  task: () => void
  perform: (action: () => Promise<void>) => Promise<void>
}

export default function DeliveryPackage({project, report, disabled, recheck, review, files, edit, task, perform}: Props) {
  const [downloading, setDownloading] = useState(false)
  const [invalid, invalidate] = useState<DeliveryCheck>()
  const stale = report.revision !== project.revision || invalid === report
  const ready = !stale && report.ready && !!report.receipt
  const approved = report.verdict === "approved"
  const movie = project.outputs.video_integration
  const viewable = project.status.video_integration === "success" && !!movie?.video_key
  const problem = report.checks.some(c => c.key === "movie" && c.status === "failed")
  const heading = stale ? "请重新检查" : report.verdict === "rejected" ? "成片已退回" :
    !ready ? "暂时无法打包" : approved ? "已人工验收" : "待人工验收"

  function download() {
    if (!ready || disabled || downloading) return
    setDownloading(true)
    void perform(async () => {
      const url = apiBase + "/projects/" + project.id + "/delivery-package?revision=" + report.revision +
        "&receipt=" + report.receipt
      // A concurrent edit or file change can invalidate the report while it is open.
      // Handle the API error here so the browser never saves a JSON response as a ZIP.
      const result = await fetch(url, {cache:"no-store"})
      if (!result.ok || !result.headers.get("content-type")?.startsWith("application/zip")) {
        invalidate(report)
        const detail = (await result.json().catch(() => null))?.detail
        throw new Error(typeof detail === "string" ? detail : "未取得交付包，请重新检查成片")
      }
      const link = document.createElement("a")
      link.download = "delivery-" + (approved ? "approved" : "preview") + "-v" + report.revision + ".zip"
      link.href = URL.createObjectURL(await result.blob())
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    }).finally(() => setDownloading(false))
  }

  return <section className="pr-panel delivery-package" aria-label="交付检查">
    <div className="pr-row dp-summary" data-state={ready ? approved ? "approved" : "preview" : "blocked"}>
      <b><FileVideo size={18}/>{heading}</b>
      {!stale && report.segments != null && <span>{report.size} · {report.duration} 秒 · {report.segments} 段</span>}
      <span>v{report.revision}</span>
    </div>
    {stale ? <p role="status">当前项目或文件已变化，旧的检查结果已失效。</p> : <>
      <ul className="dp-checks">
        {report.checks.map(c => {
          const Icon = icons[c.status]
          return <li key={c.key} data-status={c.status}>
            <b><Icon size={15}/>{labels[c.key]}<span className="sr-only">{statuses[c.status]}</span></b>
            <span>{c.detail}</span>
          </li>
        })}
      </ul>
      {ready && <div className="pr-preview">
        <div className="pr-row"><b>交付内容</b><small>ZIP · {report.files.length+1} 个文件</small></div>
        {report.files.map(f => <div className="dp-file" key={f.name}>
          <div className="pr-row"><b>{f.name}</b>
            {f.source === "timeline" && <span>按时间线还原</span>}<span>{fileSize(f.size)}</span>
          </div>
          <code>SHA-256 {f.sha256}</code>
        </div>)}
        <div className="pr-row dp-file"><b>delivery.json</b><span>验收状态、规格和文件校验值</span></div>
        <small>仅包含以上文件。原片、工程记录、对话和验收意见保留在项目中。</small>
      </div>}
    </>}
    <div className="pr-row dp-actions">
      <button className="vs-secondary" disabled={disabled} onClick={recheck}>
        <RefreshCw size={14}/>重新检查
      </button>
      {!stale && <>
        {viewable && !problem && <button className="vs-secondary" disabled={disabled} onClick={review}>
          查看与验收成片
        </button>}
        {(problem && !!movie?.video_key || report.files.some(f => f.source === "timeline")) &&
          <button className="vs-secondary" disabled={disabled} onClick={files}><FileCheck2 size={14}/>检查工程文件</button>}
        {!ready && project.run?.pending.length && project.director_task?.deliverable === "mp4" ?
          <button className="vs-secondary" disabled={disabled} onClick={task}>查看任务进度</button> :
          !ready && <button className="vs-secondary" disabled={disabled} onClick={edit}>打开剪辑台</button>}
        {ready && <button className="vs-primary" disabled={disabled} onClick={download}>
          {downloading ? <><LoaderCircle className="animate-spin" size={15}/>正在打包…</> :
            <><Download size={15}/>{approved ? "下载验收交付包" : "下载待审交付包"}</>}
        </button>}
      </>}
    </div>
  </section>
}
