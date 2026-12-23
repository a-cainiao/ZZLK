import { useRef, useState } from "react"
import { Check, Download, Film } from "lucide-react"
import { apiBase, call, type VideoCatalog, type VideoTake } from "./client"
import { choiceLabel, money } from "./VideoControls"

export function ClipPlayer({ project, url, uhd, label, samples: checked, ranges }: {
  project: string; url: string; uhd?: boolean; label: string; samples?: number[]; ranges?: [number, number][]
}) {
  const video = useRef<HTMLVideoElement>(null)
  const samples = checked?.length ? checked : ranges?.flatMap(([a, b]) =>
    [.05, .5, .95].map(t => Number((a + (b - a) * t).toFixed(3))))
  const [range, selectRange] = useState(0)
  const active = range * 3 < (samples?.length || 0) ? range : 0
  const [copy, setCopy] = useState("")
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  const [error, fail] = useState("")
  const path = "/projects/" + project
  const key = url.slice("studio-clip://".length)
  async function convert() {
    setPending(true)
    fail("")
    try {
      const result = await call<{ key: string }>(path + "/playback/" + key, {})
      setCopy(result.key)
      setFailed(false)
    } catch (e) {
      fail(e instanceof Error ? e.message : "预览转换失败")
    } finally {
      setPending(false)
    }
  }
  return <div className="vc-player">
    <video ref={video} controls preload="metadata" aria-label={label} onError={() => setFailed(true)}
      src={apiBase + path + "/media/" + (copy || key)} />
    {!!samples?.length && <div className="pr-row">
      {ranges && ranges.length > 1 && <select aria-label="原片抽看区间" value={active} onChange={e => selectRange(+e.target.value)}>
        {ranges.map(([start, end], i) => <option key={i} value={i} disabled={i * 3 >= samples.length}>
          原片 {start}–{end} 秒
        </option>)}
      </select>}
      {samples.slice(active * 3, active * 3 + 3).map((t,i) =>
      <button className="vc-link" key={i} onClick={() => {
        if (video.current) {video.current.pause(); video.current.currentTime = t}
      }}>{["起幅","中段","落幅"][i]} · {t}s</button>)}</div>}
    {(failed || uhd || copy) && <div className="vc-heading">
      <small>{failed ? "浏览器无法播放，可下载原片。" : copy ? "本机 720p 预览 · 原片已保留" : "4K 原片"}</small>
      {!copy && <button className="vc-link" disabled={pending} onClick={convert}>
        {pending ? "本机转换中…" : "生成兼容预览"}
      </button>}
    </div>}
    {error && <p role="alert" className="vs-error">{error}</p>}
  </div>
}

export function TakeInfo({ row, catalog }: { row: VideoTake; catalog: VideoCatalog }) {
  const spec = row.video_spec
  const usage = row.generation_metadata
  const simulated = row.video_url.startsWith("mock://")
  const amount = usage?.usage_fen ?? spec?.estimated_fen
  return <div className="vc-take-info">
    <strong>V{row.version_number || 1} · {spec ? choiceLabel(catalog, spec) : row.source === "local" ? "导入原片" : "历史片段"}
      {simulated && " · 模拟"}</strong>
    <small>{row.duration} 秒{row.frame_mode && (row.frame_mode === "first_last_frame" ? " · 首尾帧" : " · 首帧")}
      {spec?.request_duration && spec.request_duration > row.duration && " · 原片 " + spec.request_duration + " 秒，合成时截取开头"}
      {(usage?.actual_size || row.size) && " · " + (usage?.actual_size || row.size)}
      {amount != null && " · " + (usage?.usage_fen != null ? "按用量估算 " : simulated ? "真实生成约 " : "预估 ") + money(amount)}
    </small>
    {usage?.task_id && <small>任务 {usage.task_id}{usage.completion_tokens != null && " · " + usage.completion_tokens + " tokens"}</small>}
    {!!row.asset_versions?.length && <small>素材 {row.asset_versions.map((a) => a.name + (a.version ? " v" + a.version : "")).join("、")}</small>}
  </div>
}

export function TakeHistory({ project, catalog, history, locked, disabled, duration, adopt }: {
  project: string
  catalog: VideoCatalog
  history: VideoTake[]
  locked: boolean
  disabled: boolean
  duration: number
  adopt: (id: string) => void
}) {
  if (!history.length) return null
  return <details className="vc-history">
    <summary>对比其他版本 · {history.length}</summary>
    <p>{locked ? "当前镜头已锁定，解锁后可切换。" : "采用旧版会保留当前版本，重新合成前需复核片段。"}</p>
    <div>
      {history.slice().sort((a, b) => (b.version_number || 0) - (a.version_number || 0)).map((row) =>
        <article key={row.version_id}>
          <TakeInfo catalog={catalog} row={row} />
          {row.video_url.startsWith("studio-clip://") ?
            <ClipPlayer project={project} label={"播放视频 V" + row.version_number} url={row.video_url}
              uhd={row.video_spec?.resolution === "4k"} /> :
            <div className="vc-placeholder"><Film size={15} />模拟版本 · 无原片</div>}
          <details><summary>{row.source === "local" ? "原片名称" : "视频提示词"}</summary><pre>{row.description}</pre></details>
          <div className="vc-heading">
            <button type="button" className="vc-link" disabled={disabled || locked || duration !== row.duration || !row.version_id}
              onClick={() => adopt(row.version_id!)}>
              <Check size={14} />{duration !== row.duration ? "时长不符" : "采用 V" + row.version_number}
            </button>
            {row.video_url.startsWith("studio-clip://") &&
              <a download href={apiBase + "/projects/" + project + "/media/" + row.video_url.slice("studio-clip://".length)}>
                <Download size={14} />原片
              </a>}
          </div>
        </article>)}
    </div>
  </details>
}
