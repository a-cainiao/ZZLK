import { useEffect, useRef, useState } from "react"
import { Download, FileVideo, ImagePlus, Link2, Lock, Music2, Unlock, Upload, VolumeX } from "lucide-react"
import { apiBase, audioLabels, call, uploadImage, type Plan, type Project, type VideoCatalog } from "./client"
import { ClipPlayer, TakeHistory, TakeInfo } from "./VideoTakes"
import { frameKey, ReferencePreview } from "./ReferencePreview"
import { CompareFrames, Continuity } from "./Continuity"
import { MediaReview } from "./MediaReview"
import { speechRate } from "./voiceTiming"
import "./shot-media.css"

export type MediaSection = "voice" | "music" | "video" | "movie" | "frames"

type Props = {
  project: Project
  disabled: boolean
  initialShot?: number
  section?: MediaSection
  video?: VideoCatalog
  onVideo: (id: number) => void
  checkShot: (id: number) => void
  checkPackage: () => void
  speakShot: (id: number) => void
  inspectCandidate: (scene: number, clipId: string) => void
  openEdit: () => void
  update: (p: Project) => void
  previewFrames: (ids: number[]) => void
  exportPlan: (mode: NonNullable<Plan["export_mode"]>) => void
}
export function ShotMedia({ project: p, disabled, initialShot, section, update, exportPlan, previewFrames, video, onVideo,
  checkShot, checkPackage, speakShot, inspectCandidate, openEdit }: Props) {
  const shots = p.outputs.storyboard || []
  const media = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!section) return
    const frame = requestAnimationFrame(() => {
      const panel = media.current?.querySelector<HTMLElement>('[data-media="' + section + '"]')
      panel?.focus({preventScroll: true})
      panel?.scrollIntoView({block: "center"})
    })
    return () => cancelAnimationFrame(frame)
  }, [section])
  const [selected, select] = useState(initialShot || 1)
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const [working, wait] = useState(false)
  const [continuity, showContinuity] = useState(false)
  const [first, setFirst] = useState<string>()
  const [last, setLast] = useState<string>()
  const [offset, setOffset] = useState(0)
  const [file, choose] = useState<File>()
  const [voice, speak] = useState<boolean>()
  const mix = p.edit_decision?.mix
  const mode = p.settings.audio_mode ?? (p.settings.voiceover ? "narration" : "source")
  const canNarrate = mode === "narration" && p.settings.voiceover
  const usesMusic = mode === "music" || !!mix?.music
  const musicMissing = usesMusic && (!p.settings.music_key || !!p.review.music_issue)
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
  const report = p.valid.quality_check?.includes(selected) ? p.outputs.quality_check?.find(r => r.scene_index === selected) : null
  const take = p.outputs.voiceover?.find(r => r.scene_index === selected)
  const voiceLocked = !!p.locks.voiceover?.includes(selected)
  const versions = p.voice_versions?.filter(r => r.scene_index === selected)
    .sort((a,b) => (b.version_number || 0) - (a.version_number || 0))
  const missingSpeech = p.review.missing_speech?.includes(selected)
  const local = clip?.video_url?.startsWith("studio-clip://")
  const unavailable = local && p.valid.video_generation?.includes(selected) && !p.review.local_clips.includes(selected)
  const footage = (p.outputs.video_generation || []).filter(
    (row) => row.video_url.startsWith("studio-clip://") && p.valid.video_generation?.includes(row.scene_index)
  )
  const wanted = new Set(p.edit_decision?.cuts.map(c => c.scene_index) ?? shots.map(s => s.scene_index))
  const useVoice = mix ? !!mix.narration : voice ?? (!!Object.keys(p.voice_approvals || {}).some(i => wanted.has(+i)) ||
    !!p.outputs.voiceover?.some(v => !!v.source && wanted.has(v.scene_index) && p.valid.voiceover?.includes(v.scene_index)))
  const localCount = footage.filter(r => wanted.has(r.scene_index) && p.review.local_clips.includes(r.scene_index)).length
  const matches = p.review.clip_matches?.[selected]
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
    if (busy || !usesMusic) return
    void action(async () => {
      if (!/\.(mp3|wav|m4a)$/i.test(track.name)) throw new Error("背景音乐支持 MP3、WAV 和 M4A 文件。")
      if (!track.size || track.size > 32 * 1024 * 1024) throw new Error("音乐文件不能为空，大小不能超过 32 MiB。")
      const body = new FormData()
      body.set("file", track)
      const response = await fetch(apiBase + path + "/music?revision=" + p.revision + (mix ? "&mixing=true" : ""),
        { method: "POST", body })
      const data = await response.json().catch(() => null)
      if (!response.ok || !data) {
        throw new Error(typeof data?.detail === "string" ? data.detail : "背景音乐导入失败，请检查音频文件。")
      }
      update(data)
    }, "已保存全片背景音乐，可试听。")
  }
  function importRecording(recording: File) {
    if (busy) return
    void action(async () => {
      if (!recording.size || recording.size > 32 * 1024 * 1024) throw new Error("录音不能为空或超过 32 MiB。")
      const body = new FormData()
      body.set("file", recording)
      const response = await fetch(apiBase + path + "/recordings/" + selected + "?revision=" + p.revision,
        {method: "POST", body})
      const data = await response.json().catch(() => null)
      if (!response.ok || !data?.id) throw new Error(typeof data?.detail === "string" ? data.detail : "录音导入失败")
      update(data)
    }, "本镜录音已导入。请试听并确认定版，画面和其他镜头保持原样。")
  }
  function pin(node: string) {
    const locked = p.locks[node]?.includes(selected) || false
    return (
      <button
        type="button"
        className={node === "voiceover" ? "vs-secondary" : undefined}
        aria-pressed={locked}
        disabled={busy || (!locked && !p.valid[node]?.includes(selected))}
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
        {node === "voiceover" ? locked ? "解锁旁白" : "锁定旁白" : locked ? "已锁定" : "锁定结果"}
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
    <div className="shot-media" ref={media}>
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
          {p.edit_decision && "本次剪辑 · "}本地片段 {localCount} / {wanted.size}
        </span>
      </div>
      <CompareFrames project={p} />
      <div className="sm-grid">
        <section data-media="frames" tabIndex={-1} aria-label={"第 " + selected + " 镜参考图"}>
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
          {frames?.first_frame_url?.startsWith("studio-reference://") && first === undefined && last === undefined &&
            <MediaReview project={p} key={selected} update={update} disabled={busy}
              target="generate_ref_images" id={selected} saved={frames.review}/>}
          {p.recovered_frames?.filter(r => r.scene_index === selected).map(r =>
            <button key={r.operation} className="vs-secondary" disabled={busy || p.locks.generate_ref_images?.includes(selected)}
              onClick={() => {
                if (r.tail_only) {
                  setLast(r.keys[0])
                  notify("原首帧不可用，已载入候选尾帧。请核对或上传首帧后保存。")
                } else {
                  setFirst(r.keys[0])
                  setLast(r.keys[1] || "")
                  notify("已载入候选参考图，保存前请核对当前分镜。")
                }
              }}>{r.tail_only ? "查看已取回的候选尾帧" : "查看已取回的候选参考图"}</button>)}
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
        <section key={selected} data-media="video" tabIndex={-1} aria-label={"第 " + selected + " 镜视频"}>
          <div className="sm-head">
            <b>已有视频片段</b>
            {video && <button className="vc-link" disabled={busy} onClick={() => onVideo(selected)}>视频规格</button>}
            {pin("video_generation")}
          </div>
          {p.auto_delivery?.enabled && p.auto_delivery.shots.includes(selected) &&
            <small className="pr-armed">已开启一次自动交付。导入、换片或审片通过后，条件齐备即导出本地 MP4。</small>}
          {video && clip && <TakeInfo row={clip} catalog={video} />}
          {p.review.stale_references?.includes(selected) && <div className="pr-preview">
            <small>剪辑还在使用本镜的旧版。可以按新入点同步所有引用，保留各段裁切时长。</small>
            <button type="button" className="vs-secondary" disabled={busy} onClick={openEdit}>核对剪辑引用</button>
          </div>}
          {unavailable &&
            <p className="vs-error">原片缺失或内容变化。可在「历史 → 检查工程文件」补回原件，或选用其他片段。</p>}
          {!!matches?.length && <details className="pr-review" open={!local || unavailable || clip?.review?.verdict === "rejected"}>
            <summary>导演推荐 · 可用候选短片 {matches.length} 段</summary>
            <small>根据素材版本、画幅与时长筛选，实际画面需人工核对。</small>
            {matches.map(({clip_id, reason}) => {
              const candidate = p.asset_clips?.find(c => c.clip_id === clip_id)
              return candidate && <div className="pr-preview" key={clip_id}>
                <b>{candidate.action.slice(0, 80)}</b>
                <small>{reason} · {candidate.duration} 秒</small>
                <button className="vs-secondary" disabled={busy} onClick={() => inspectCandidate(selected, clip_id)}>对比并预览采用范围</button>
              </div>
            })}
          </details>}
          {clip && !p.valid.video_generation?.includes(selected) && (
            <p className="vs-error">此片段已过期，重新导入或制作后才会参与合成。</p>
          )}
          {local && clip && !unavailable ? (
            <ClipPlayer key={clip.video_url} project={p.id} url={clip.video_url} samples={report?.samples}
              ranges={p.review.review_ranges?.[selected] ?? report?.ranges}
              uhd={clip.video_spec?.resolution === "4k"} label="当前视频版本" />
          ) : (
            <div className="sm-video">
              <FileVideo size={23} />
              {unavailable ? "原片暂不可用" : clip ? "模拟片段，可替换为本地原片" : "导入视频可跳过生图和视频生成"}
            </div>
          )}
          {report && !unavailable && <div className="pr-report">
            <b>结构通过 · {report.file_status === "passed" ? "文件可解码" : report.file_status === "failed"
              ? "文件检查失败" : report.file_status === "simulated" ? "模拟记录" : "未检查文件"} · {report.visual_check}</b>
            <small>{report.checks.join(" · ")}</small>
            {report.ranges?.length === 1 && <small>原片检查区间 · {report.ranges[0].join("–")} 秒</small>}
            {!!report.ranges && report.ranges.length > 1 && <small>共 {report.ranges.length} 个不同的原片区间，可在播放器下方切换抽看。</small>}
            {report.warnings?.map(s => <p key={s} className="pr-warning">{s}</p>)}
          </div>}
          {local && clip && !unavailable && p.valid.video_generation?.includes(selected) && <>
            <button disabled={busy} className="vs-secondary" onClick={() => checkShot(selected)}>检查第 {selected} 镜文件与画面</button>
            <MediaReview project={p} update={update} disabled={busy} target="video_generation" id={selected} saved={clip.review} />
          </>}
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
          {local && clip && !unavailable && (
            <a href={fileUrl(clip.video_url.slice("studio-clip://".length))} download>
              <Download size={14} />
              下载原片
            </a>
          )}
        </section>
      </div>
      {canNarrate && <div className="pr-preview" key={selected} data-media="voice" tabIndex={-1} role="region"
        aria-label={"第 " + selected + " 镜旁白"}>
        {p.auto_delivery?.enabled && p.auto_delivery.mode === "narration" && p.auto_delivery.shots.includes(selected) &&
          <small className="pr-armed">已开启一次自动交付。声音定版并补齐原片后即按任务要求导出。</small>}
        <div className="pr-row"><b>第 {selected} 镜旁白</b>
          {(voiceLocked || (take?.audio_url.startsWith("studio-speech://") && p.valid.voiceover?.includes(selected))) && pin("voiceover")}
          <label className="vs-secondary"><Upload size={14}/>导入本镜录音
            <input type="file" className="sr-only" aria-label="导入本镜录音" accept=".wav,.mp3,.m4a"
              disabled={busy || voiceLocked || !p.valid.storyboard?.includes(selected) || !shot.dialogue_or_voiceover?.trim()}
              onChange={e => {const f = e.target.files?.[0]; e.target.value = ""; if (f) importRecording(f)}} />
          </label>
          <button className="vs-secondary" disabled={busy || voiceLocked} onClick={() => speakShot(selected)}>预览本镜配音</button></div>
        {voiceLocked && <small>本镜旁白已锁定。仍可修改字幕或提交验收意见，更换声音或台词前请解锁。</small>}
        <small>{shot.dialogue_or_voiceover?.trim() ? "录音支持 WAV、MP3、M4A，最大 32 MiB。短录音末尾补静音，超过 " +
          (p.review.recording_limits?.[selected] ?? shot.duration) + " 秒需先裁短。导入只替换当前镜头的试听。" : "请先在分镜中填写本镜旁白或对白。"}</small>
        {p.review.voice_overruns?.includes(selected) && <p className="pr-warning">
          定版旁白超出剪辑时长。可请导演「按定版旁白调整剪辑」，也可以换用更短的录音。
        </p>}
        {missingSpeech ? <p className="pr-warning">试听文件已缺失或内容发生变化，请重新配音或导入录音并确认。</p>
        : take?.audio_url.startsWith("studio-speech://") && p.valid.voiceover?.includes(selected) ? <>
          <p>V{take.version_number || 1} · {take.text}</p>
          {take.source === "recording" && <small>本地录音 · {take.recording_name} · {take.recording_duration} 秒 · 确认定版后用于旁白交付</small>}
          <audio controls preload="metadata" src={fileUrl(take.audio_url.replace("studio-speech://", ""))} aria-label="试听本镜旁白" />
          <MediaReview key={take.audio_url} project={p} update={update} disabled={busy} target="voiceover" id={selected} saved={take.review}/>
        </> : <small>{p.voice_approvals?.[selected] ? "原定版已过期，请重新配音并确认。" : "先合成试听 WAV，确认后可用于成片。"}</small>}
        {p.voice_approvals?.[selected] && (missingSpeech || !take?.review || !p.valid.voiceover?.includes(selected)) &&
          <div className="pr-row">
            <button className="vs-secondary" disabled={busy} onClick={() => action(async () => {
              update(await call<Project>(path + "/review", {
                revision:p.revision, scene_index:selected, target:"voiceover", verdict:"clear",
              }))
            }, "已撤销旧版意见，原音轨保留在历史版本中。")}>撤销上一版旁白意见</button>
            <small>撤销后，导出时会按当前非空台词重新合成未定版旁白。</small>
          </div>}
        {!!versions?.length && <details className="pr-review sm-versions">
          <summary>对比其他旁白版本 · {versions.length}</summary>
          <small>切换后保留当前试听和画面，只更新本镜声音。字幕、时间线和交付结果需重新核对。</small>
          {versions.map(v => {
            const reason = !p.valid.storyboard?.includes(selected) ? "分镜待更新" :
              v.text !== shot.dialogue_or_voiceover ? "台词已变化" : v.duration !== shot.duration ? "时长已变化" : ""
            const verdict = v.review?.verdict === "approved" ? "已定版" : v.review?.verdict === "rejected" ? "已退回" : "待确认"
            return <div className="sm-voice-version" key={v.version_id}>
              <div className="pr-row">
                <b>V{v.version_number} · {v.recording_name || "离线配音"}</b>
                <small>{v.wav_frames ? +(v.wav_frames / speechRate).toFixed(3) : v.duration} 秒 · {verdict}</small>
              </div>
              <p>{v.text}</p>
              {v.review?.note && <small>意见 · {v.review.note}</small>}
              <audio controls preload="none" src={fileUrl(v.audio_url.replace("studio-speech://", ""))}
                aria-label={"试听旁白 V" + v.version_number} />
              <button className="vs-secondary" disabled={busy || voiceLocked || !!reason} onClick={() => action(async () => {
                update(await call<Project>(path + "/voice-version", {
                  revision:p.revision, scene_index:selected, version_id:v.version_id,
                }))
              }, "已切换到旁白 V" + v.version_number + "，原验收状态为「" + verdict + "」。")}>
                {reason || "采用旁白 V" + v.version_number}
              </button>
            </div>
          })}
        </details>}
      </div>}
      {usesMusic && (
        <section className="sm-music" aria-label="全片背景音乐" data-media="music" tabIndex={-1}>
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
          <p>支持 MP3、WAV、M4A，最大 32 MiB。{mix ? "沿用剪辑台混音，配乐音量 " + mix.music + "%。" : "导出时仅保留配乐。"}</p>
          {p.auto_delivery?.enabled && <small className="pr-armed">已开启一次自动交付。配乐导入且满足原任务要求后即在本机导出。</small>}
          {p.settings.music_key && !musicMissing ? (
            <div className="sm-music-player">
              <span>{p.settings.music_name || "已导入背景音乐"}</span>
              <audio controls preload="none" aria-label="试听背景音乐"
                src={apiBase + path + "/music/" + encodeURIComponent(p.settings.music_key)} />
            </div>
          ) : <p className="pr-warning">{p.review.music_issue || "请先导入音乐。"}</p>}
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
              disabled={busy || !canNarrate || !!mix}
              checked={canNarrate && useVoice}
              onChange={(e) => speak(e.target.checked)}
            />{" "}
            {mix ? "采用剪辑台混音设置" : "用离线旁白替换原声"}
          </label>
        )}
        <button
          className="vs-primary"
          disabled={busy || localCount !== wanted.size || musicMissing}
          onClick={() => exportPlan(mode === "music" || mode === "silent" ? mode :
            canNarrate && useVoice ? "narration" : "source")}
        >
          预览本地导出计划
        </button>
      </div>
      {movie?.video_key && (
        <>
          <video
            className="sm-output"
            data-media="movie"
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
              <a href={apiBase + path + "/subtitles.srt"} download={p.title + ".srt"}>
                <Download size={14} />
                下载字幕
              </a>
            )}
          </div>
          {movie.sha256 && <div className="pr-preview">
            <div className="pr-row">
              <b>交付检查 · {movie.duration?.toFixed(3)} 秒 · {movie.audio_mode} · {movie.size}</b>
              <button className="vs-secondary" disabled={busy} onClick={checkPackage}>检查成片交付包</button>
            </div>
            <small>时间线 {movie.timeline_hash?.slice(0,16)} · 成片 SHA-256 {movie.sha256}</small>
            <MediaReview project={p} update={update} disabled={busy} target="video_integration" id={0} saved={movie.review}/>
          </div>}
        </>
      )}
    </div>
  )
}
