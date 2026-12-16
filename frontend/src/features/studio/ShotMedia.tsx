import { useState } from "react"
import { Download, FileVideo, ImagePlus, Link2, Lock, Music2, Unlock, Upload, VolumeX } from "lucide-react"
import { apiBase, audioLabels, call, uploadImage, type Plan, type Project, type VideoCatalog } from "./client"
import { ClipPlayer, TakeHistory, TakeInfo } from "./VideoTakes"
import { frameKey, ReferencePreview } from "./ReferencePreview"
import { CompareFrames, Continuity } from "./Continuity"
import "./shot-media.css"

type Props = {
  project: Project
  disabled: boolean
  initialShot?: number
  video?: VideoCatalog
  onVideo: (id: number) => void
  update: (p: Project) => void
  previewFrames: (ids: number[]) => void
  exportPlan: (mode: NonNullable<Plan["export_mode"]>) => void
}
export function ShotMedia({ project: p, disabled, initialShot, update, exportPlan, previewFrames, video, onVideo }: Props) {
  const shots = p.outputs.storyboard || []
  const [selected, select] = useState(initialShot || 1)
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const [working, wait] = useState(false)
  const [continuity, showContinuity] = useState(false)
  const [first, setFirst] = useState<string>()
  const [last, setLast] = useState<string>()
  const [offset, setOffset] = useState(0)
  const [file, choose] = useState<File>()
  const [voice, speak] = useState(false)
  const mode = p.settings.audio_mode ?? (p.settings.voiceover ? "narration" : "source")
  const canNarrate = mode === "narration" && p.settings.voiceover
  const musicMissing = mode === "music" && !p.settings.music_key
  const path = "/projects/" + p.id
  const fileUrl = (key: string) => apiBase + path + "/media/" + key
  const shot = shots.find((row) => row.scene_index === selected)
  const frames = p.outputs.generate_ref_images?.find((row) => row.scene_index === selected)
  const design = p.shot_design?.find((s) => s.scene_index === selected)
  const previousCount = frames?.generation_metadata?.asset_reference_count
  const pendingCards = (p.assets || []).filter((a) => a.locked && a.references.length &&
    (design?.asset_ids?.includes(a.id) ?? (!a.scene_indexes.length || a.scene_indexes.includes(selected))))
  const refs = [first ?? frameKey(frames?.first_frame_url), last ?? frameKey(frames?.last_frame_url)]
  const clip = p.outputs.video_generation?.find((row) => row.scene_index === selected)
  const local = clip?.video_url?.startsWith("studio-clip://")
  const footage = (p.outputs.video_generation || []).filter(
    (row) => row.video_url.startsWith("studio-clip://") && p.valid.video_generation?.includes(row.scene_index)
  )
  const movie = p.status.video_integration === "success" ? p.outputs.video_integration : undefined
  const busy = disabled || working
  function pick(id: number) {
    select(id)
    fail("")
    notify("")
    setFirst(undefined)
    setLast(undefined)
    setOffset(0)
    choose(undefined)
  }
  async function action(fn: () => Promise<void>, done: string) {
    wait(true)
    fail("")
    notify("")
    try {
      await fn()
      notify(done)
    } catch (e) {
      fail(e instanceof Error ? e.message : "操作未完成")
    } finally {
      wait(false)
    }
  }
  function importMusic(track: File) {
    if (busy || mode !== "music") return
    void action(async () => {
      if (!/\.(mp3|wav|m4a)$/i.test(track.name)) throw new Error("背景音乐支持 MP3、WAV 和 M4A 文件。")
      if (!track.size || track.size > 32 * 1024 * 1024) throw new Error("音乐文件不能为空，大小不能超过 32 MiB。")
      const body = new FormData()
      body.set("file", track)
      const response = await fetch(apiBase + path + "/music?revision=" + p.revision, { method: "POST", body })
      const data = await response.json().catch(() => null)
      if (!response.ok || !data) {
        throw new Error(typeof data?.detail === "string" ? data.detail : "背景音乐导入失败，请检查音频文件。")
      }
      update(data)
    }, "已保存全片背景音乐，可试听。")
  }
  function pin(node: string) {
    const locked = p.locks[node]?.includes(selected) || false
    return (
      <button
        type="button"
        aria-pressed={locked}
        disabled={busy || !p.valid[node]?.includes(selected)}
        onClick={() =>
          action(
            async () =>
              update(
                await call<Project>(path + "/lock", {
                  revision: p.revision,
                  scene_index: selected,
                  node,
                  locked: !locked,
                })
              ),
            locked ? "已解锁" : "已锁定，重跑前需先解锁或选择复用"
          )
        }
      >
        {locked ? <Lock size={14} /> : <Unlock size={14} />}
        {locked ? "已锁定" : "锁定结果"}
      </button>
    )
  }
  if (!shot) return <p>请先建立分镜。</p>
  if (continuity) return (
    <div className="shot-media">
      <Continuity project={p} source={selected} disabled={busy} update={update}
        previewFrames={previewFrames} close={() => showContinuity(false)} />
    </div>
  )
  return (
    <div className="shot-media">
      <div className="sm-head">
        <select
          disabled={busy}
          aria-label="镜头素材编号"
          value={selected}
          onChange={(e) => pick(+e.target.value)}
        >
          {shots.map((s) => (
            <option key={s.scene_index} value={s.scene_index}>
              第 {s.scene_index} 镜 · {s.title || s.description.slice(0, 20)} · {s.duration} 秒
            </option>
          ))}
        </select>
        <span>
          本地片段 {footage.length} / {shots.length}
        </span>
      </div>
      <CompareFrames project={p} />
      <div className="sm-grid">
        <section>
          <div className="sm-head">
            <b>镜头参考图</b>
            {pin("generate_ref_images")}
          </div>
          {frames && !p.valid.generate_ref_images?.includes(selected) && (
              <p className="vs-error">{p.retained_first?.includes(selected)
                ? "首帧可以复用。可对导演说“只给第 " + selected + " 镜补尾帧”。"
                : "此镜参考图已过期，当前显示的是历史版本。"}</p>
          )}
          <div className="sm-frames">
            {refs.map((key, index) => (
              <div className="sm-frame-slot" key={index}>
                {key ? (
                  <ReferencePreview key={key} projectId={p.id} imageKey={key}
                    title={"第 " + selected + " 镜" + (index ? "尾帧" : "首帧")} />
                ) : null}
                <label className={key ? "sm-replace" : ""}>
                <ImagePlus size={key ? 14 : 23} />
                <span>
                  {index ? "尾帧" : "首帧"} ·{" "}
                  {key ? "更换" : (index ? frames?.last_frame_url : frames?.first_frame_url) ? "模拟 · 上传替换" : "上传"}
                </span>
                <input
                  className="sr-only"
                  type="file"
                  accept=".jpg,.jpeg,.png,.webp"
                  disabled={busy || p.locks.generate_ref_images?.includes(selected)}
                  aria-label={index ? "上传尾帧" : "上传首帧"}
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    e.target.value = ""
                    if (f)
                      action(async () => {
                        const id = await uploadImage(p.id, f)
                        if (index) setLast(id)
                        else setFirst(id)
                      }, "已上传，请保存参考图")
                  }}
                />
              </label>
              </div>
            ))}
          </div>
          <div className="sm-head">
            {refs[1] && (
              <button onClick={() => setLast("")} disabled={busy}>
                清除尾帧
              </button>
            )}
            <button
              className="vs-secondary"
              disabled={
                busy ||
                !refs[0] ||
                p.locks.generate_ref_images?.includes(selected) ||
                (first === undefined && last === undefined)
              }
              onClick={() =>
                action(async () => {
                  update(
                    await call<Project>(path + "/frames", {
                      revision: p.revision,
                      scene_index: selected,
                      first: refs[0],
                      last: refs[1],
                    })
                  )
                  setFirst(undefined)
                  setLast(undefined)
                }, "已替换参考图，可单独调试片段步骤")
              }
            >
              保存参考图
            </button>
          </div>
          {shots.length > 1 && (
            <div className="ct-info">
              {previousCount != null && <span>上次制作 · {previousCount ? "输入 " + previousCount + " 张基准图" : "未使用素材基准图"}</span>}
              {!!pendingCards.length && <span>已锁定基准 · {pendingCards.map((a) => a.name).join("、")}</span>}
              {refs.some(Boolean) && p.valid.generate_ref_images?.includes(selected) &&
                <button className="vs-secondary" disabled={busy || first !== undefined || last !== undefined}
                  onClick={() => { notify(""); showContinuity(true) }}><Link2 size={14} />设为跨镜基准</button>}
              {!p.valid.generate_ref_images?.includes(selected) && !!design?.reference_count &&
                <button className="vs-secondary" disabled={busy || first !== undefined || last !== undefined}
                  onClick={() => previewFrames([selected])}>预览第 {selected} 镜重绘</button>}
            </div>
          )}
          {!!frames?.generation_metadata?.prompts && (
            <details>
              <summary>查看实际参考图提示词</summary>
              {Object.entries(frames.generation_metadata.prompts).map(([key, text]) => (
                <div key={key}>
                  <b>{key === "first_frame" ? "首帧" : key === "last_frame" ? "尾帧" : "组图"}</b>
                  <pre>{text}</pre>
                </div>
              ))}
            </details>
          )}
        </section>
        <section key={selected}>
          <div className="sm-head">
            <b>已有视频片段</b>
            {video && <button className="vc-link" disabled={busy} onClick={() => onVideo(selected)}>视频规格</button>}
            {pin("video_generation")}
          </div>
          {video && clip && <TakeInfo row={clip} catalog={video} />}
          {clip && !p.valid.video_generation?.includes(selected) && (
            <p className="vs-error">此片段已过期，重新导入或制作后才会参与合成。</p>
          )}
          {local && clip ? (
            <ClipPlayer key={clip.video_url} project={p.id} url={clip.video_url} uhd={clip.video_spec?.resolution === "4k"} label="当前视频版本" />
          ) : (
            <div className="sm-video">
              <FileVideo size={23} />
              {clip ? "模拟片段，可替换为本地原片" : "导入视频可跳过生图和视频生成"}
            </div>
          )}
          {video && <TakeHistory project={p.id} catalog={video} disabled={busy} duration={shot.duration}
            history={(p.video_versions || []).filter((row) => row.scene_index === selected)}
            locked={!!p.locks.video_generation?.includes(selected)}
            adopt={(version_id) => action(async () => update(await call<Project>(path + "/video-version", {
              revision: p.revision, scene_index: selected, version_id,
            })), "已切换视频版本，其他镜头保持不变。")} />}
          <label className="sm-upload">
            <Upload size={14} />
            {file?.name || "选择原片 · 最大 256 MiB"}
            <input
              type="file"
              className="sr-only"
              disabled={busy || p.locks.video_generation?.includes(selected)}
              accept=".mp4,.mov,.webm,.mkv"
              onChange={(e) => choose(e.target.files?.[0])}
            />
          </label>
          <div className="sm-head">
            <label>
              入点{" "}
              <input
                type="number"
                step="0.1"
                min={0}
                max={1800}
                value={offset}
                onChange={(e) => setOffset(+e.target.value)}
              />{" "}
              秒
            </label>
            <button
              className="vs-secondary"
              disabled={busy || !file || p.locks.video_generation?.includes(selected)}
              onClick={() =>
                action(async () => {
                  if (!file) return
                  const body = new FormData()
                  body.set("file", file)
                  const res = await fetch(
                    apiBase + path + "/footage/" + selected + "?revision=" + p.revision + "&offset=" + offset,
                    { method: "POST", body }
                  )
                  const data = await res.json()
                  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "片段导入失败")
                  update(data)
                  choose(undefined)
                }, "已保存片段，原文件保持不变")
              }
            >
              截取 {shot.duration} 秒
            </button>
          </div>
          {local && clip && clip.source === "local" && (
            <small>
              已保存 {clip.description} · 原长 {clip.source_duration?.toFixed(2)} 秒 · 入点 {clip.clip_in} 秒
            </small>
          )}
          {clip && clip.source !== "local" && (
            <details>
              <summary>查看视频提示词</summary>
              <pre>{clip.description}</pre>
            </details>
          )}
          {local && clip && (
            <a href={fileUrl(clip.video_url.slice("studio-clip://".length))} download>
              <Download size={14} />
              下载原片
            </a>
          )}
        </section>
      </div>
      {mode === "music" && (
        <section className="sm-music" aria-label="全片背景音乐">
          <div className="sm-head">
            <b><Music2 size={16} />背景音乐</b>
            <label className="sm-upload">
              <Upload size={14} />
              {musicMissing ? "导入背景音乐" : "替换背景音乐"}
              <input className="sr-only" type="file" disabled={busy} accept=".mp3,.wav,.m4a"
                aria-label={musicMissing ? "导入背景音乐" : "替换背景音乐"}
                onChange={(event) => {
                  const track = event.target.files?.[0]
                  event.target.value = ""
                  if (track) importMusic(track)
                }} />
            </label>
          </div>
          <p>支持 MP3、WAV、M4A，最大 32 MiB。导出时仅保留配乐。</p>
          {p.settings.music_key ? (
            <div className="sm-music-player">
              <span>{p.settings.music_name || "已导入背景音乐"}</span>
              <audio controls preload="none" aria-label="试听背景音乐"
                src={apiBase + path + "/music/" + encodeURIComponent(p.settings.music_key)} />
            </div>
          ) : <p>请先导入音乐，再预览本地导出计划。</p>}
        </section>
      )}
      {error && (
        <div role="alert" className="vs-error">
          {error}
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
      <div className="vs-foot">
        {mode === "music" || mode === "silent" ? (
          <span className="sm-audio-mode">
            {mode === "music" ? <Music2 size={15} /> : <VolumeX size={15} />}
            {audioLabels[mode]}
          </span>
        ) : (
          <label>
            <input
              type="checkbox"
              disabled={busy || !canNarrate}
              checked={canNarrate && voice}
              onChange={(e) => speak(e.target.checked)}
            />{" "}
            用离线旁白替换原声
          </label>
        )}
        <button
          className="vs-primary"
          disabled={busy || footage.length !== shots.length || musicMissing}
          onClick={() => exportPlan(mode === "music" || mode === "silent" ? mode :
            canNarrate && voice ? "narration" : "source")}
        >
          预览本地导出计划
        </button>
      </div>
      {movie?.video_key && (
        <>
          <video
            className="sm-output"
            aria-label="成片预览"
            controls
            preload="metadata"
            src={fileUrl(movie.video_key)}
          />
          <div className="sm-head">
            <a href={fileUrl(movie.video_key)} download={p.title + ".mp4"}>
              <Download size={14} />
              下载 MP4{movie.size && " · " + movie.size}
            </a>
            {movie.subtitle_key && (
              <a href={fileUrl(movie.subtitle_key)} download={p.title + ".srt"}>
                <Download size={14} />
                下载字幕
              </a>
            )}
          </div>
        </>
      )}
    </div>
  )
}
