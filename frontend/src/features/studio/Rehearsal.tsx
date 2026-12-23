import { useEffect, useMemo, useRef, useState } from "react"
import { ArrowLeft, Clapperboard, Pause, Play, RotateCcw, SkipBack, SkipForward, Volume2, VolumeX } from "lucide-react"
import { apiBase, referenceUrl, type Cut, type Mix, type Project } from "./client"
import { frameKey } from "./ReferencePreview"
import { voiceWindows } from "./voiceTiming"
import "./rehearsal.css"

type Props = {
  project: Project
  cuts?: Cut[]
  mix: Mix | null
  selected: number[]
  startSelected: boolean
  close: (position: number, scene: number) => void
}

const time = (s: number) => {
  const ms = Math.round(s * 1000)
  return String(Math.floor(ms / 60000)).padStart(2, "0") + ":" +
    ((ms % 60000) / 1000).toFixed(3).padStart(6, "0")
}

function makeSequence(p: Project, cuts: Cut[] | undefined, mix: Mix | null) {
  const shots = (p.outputs.storyboard || []).filter(s => p.valid.storyboard?.includes(s.scene_index))
  const url = apiBase + "/projects/" + p.id + "/media/"
  const source = mix?.source ?? (p.settings.audio_mode === "source" ? 100 : 0)
  const narration = mix?.narration ?? (p.settings.voiceover ? 100 : 0)
  // Without a saved cut, keep a place for *every* shot, even before step 07.
  const sequence = cuts || shots.map(s => ({scene_index:s.scene_index, duration:s.duration}))
  const fits = voiceWindows(sequence)
  return sequence.map(({scene_index:i, duration}, position) => {
    const shot = shots.find(s => s.scene_index === i)
    const cut = cuts?.[position]
    const clip = p.valid.video_generation?.includes(i) && p.outputs.video_generation?.find(v =>
      v.scene_index === i && (!cut || v.version_id === cut.version_id))
    const rejected = clip && clip.review?.verdict === "rejected"
    const failed = p.valid.quality_check?.includes(i) && p.outputs.quality_check?.some(q =>
      q.scene_index === i && q.file_status === "failed")
    const key = clip && !rejected && !failed && p.review.local_clips.includes(i) &&
      /^studio-clip:\/\/([a-f0-9]{32}\.(?:mp4|webm|mov|mkv))$/.exec(clip.video_url)?.[1]
    const frame = p.valid.generate_ref_images?.includes(i) ? p.outputs.generate_ref_images?.find(f =>
      f.scene_index === i && f.review?.verdict !== "rejected") : undefined
    const voice = p.valid.voiceover?.includes(i) ? p.outputs.voiceover?.find(v => v.scene_index === i) : undefined
    const wav = narration && voice?.review?.verdict === "approved" && !p.review.missing_speech?.includes(i) &&
      /^studio-speech:\/\/([a-f0-9]{32}\.wav)$/.exec(voice.audio_url)?.[1]
    const tooShort = !!wav && !fits[position](voice?.review?.content_seconds || 0)
    const sub = p.valid.subtitles?.includes(i) ? p.outputs.subtitles?.find(s => s.scene_index === i) : undefined
    const caption = sub?.text ?? (shot?.caption || (p.settings.voiceover ? shot?.dialogue_or_voiceover : ""))
    return {
      i, position, duration, title: shot?.title || "第 " + i + " 镜", description:shot?.description,
      caption, draftCaption: !sub, video: key ? url + key : "", wav: wav && !tooShort ? url + wav : "",
      tooShort, speechEnd: voice?.review?.content_seconds ?? duration,
      source: cut?.muted ? 0 : source, narration, clipIn:cut?.clip_in ?? (clip && clip.clip_in || 0),
      fade: cut?.transition === "fade", first:frameKey(frame?.first_frame_url), last:frameKey(frame?.last_frame_url),
      reason: rejected ? "片段已退回" : failed ? "文件异常" : !clip && cut ? "引用版本已变化" : "待补原片",
    }
  })
}

function timed(rows: ReturnType<typeof makeSequence>) {
  let t = 0
  return rows.map(row => {
    const start = t
    t = Math.round((start + row.duration) * 1e6) / 1e6
    return {...row, start, end:t}
  })
}

function MusicBed({src, clock, playing, level, failed}: {
  src: string; clock: number; playing: boolean; level: number; failed: () => void
}) {
  const ref = useRef<HTMLAudioElement>(null)
  const [duration, setDuration] = useState(0)
  // Keep a single looping element across cuts. Jumping to a subset of shots
  // must still play their actual position in the full, possibly unsaved edit.
  useEffect(() => {
    const track = ref.current
    if (!track || !Number.isFinite(duration) || !duration) return
    const target = clock % duration
    const drift = Math.abs(target - track.currentTime)
    if ((!playing && drift > .002) || Math.min(drift, Math.abs(duration - drift)) > .12) {
      track.currentTime = target
    }
  }, [clock, duration, playing])
  useEffect(() => {
    if (ref.current) ref.current.volume = level
  }, [level])
  useEffect(() => {
    const track = ref.current
    if (!track || !playing) return
    let active = true
    void track.play().catch(() => { if (active) failed() })
    return () => {
      active = false
      track.pause()
    }
  }, [playing, src])
  return <audio ref={ref} aria-label="预演配乐" src={src} preload="auto" loop
    onLoadedMetadata={e => setDuration(e.currentTarget.duration)} onError={failed}/>
}

export function Rehearsal({project: p, cuts, mix, selected, startSelected, close}: Props) {
  const all = useMemo(() => timed(makeSequence(p, cuts, mix)), [p, cuts, mix])
  const [scope, setScope] = useState<"all" | "selection" | number>(startSelected ? "selection" : "all")
  const rows = useMemo(() => timed(all.filter(r => scope === "all" ||
    (scope === "selection" ? selected.includes(r.i) : r.position === scope))), [all, scope, selected])
  const [cursor, move] = useState(0)
  const [seek, refresh] = useState(0)
  const [playing, play] = useState(false)
  const [sound, listen] = useState(false)
  const [waitingFor, buffering] = useState<number>()
  const [broken, mark] = useState<string[]>([])
  const video = useRef<HTMLVideoElement>(null)
  const audio = useRef<HTMLAudioElement>(null)
  const playlist = useRef<HTMLDivElement>(null)
  const end = rows.at(-1)?.end ?? 0
  const index = cursor >= end ? rows.length - 1 : rows.findIndex(r => cursor < r.end)
  const item = rows[index]
  const position = item?.position
  const local = item ? Math.max(0, Math.min(cursor - item.start, item.duration)) : 0
  const footage = item?.video && !broken.includes(item.video) ? item.video : ""
  const speech = item?.wav && !broken.includes(item.wav) ? item.wav : ""
  const music = mix?.music ?? (p.settings.audio_mode === "music" ? 100 : 0)
  const musicSrc = music && p.settings.music_key && !p.review.music_issue
    ? apiBase + "/projects/" + p.id + "/music/" + encodeURIComponent(p.settings.music_key) : ""
  const canPlayMusic = !!musicSrc && !broken.includes(musicSrc)
  const scale = Math.max(100, music, mix?.source ?? 0, mix?.narration ?? 0)
  const held = !!footage && waitingFor === position
  // This monitor uses approved voice timing for a soft attack/release. The
  // exported mix uses the actual PCM sidechain, including pauses within a line.
  const duck = speech && mix?.duck ? Math.max(0, Math.min(1, local / .02, (item.speechEnd + .38 - local) / .38)) : 0
  const last = !!item?.last && local >= item.duration / 2
  const still = last ? item.last : item?.first || item?.last
  const frame = still && !broken.includes(still) ? still : ""
  const fadeLength = Math.min(.35, (item?.duration || 1) / 3)
  const opacity = item?.fade && playing ? Math.min(1, local / fadeLength, (item.duration - local) / fadeLength) : 1
  function jump(value: number) {
    move(value)
    refresh(n => n + 1)
  }
  function switchTo(next: typeof scope) {
    play(false)
    setScope(next)
    jump(0)
  }
  function unavailable(key: string) {
    mark(keys => keys.includes(key) ? keys : [...keys, key])
  }
  useEffect(() => {
    const node = playlist.current?.querySelector<HTMLElement>("[aria-current=true]")
    if (node && playlist.current) {
      const list = playlist.current
      const top = node.getBoundingClientRect().top - list.getBoundingClientRect().top
      if (top < 0 || top + node.offsetHeight > list.clientHeight) list.scrollTop += top
    }
  }, [position, scope])

  useEffect(() => {
    if (!item) return
    const film = video.current
    const voice = audio.current
    let alive = true, handle = 0
    const from = local
    const offset = item.clipIn
    if (film) {
      film.currentTime = offset + Math.min(from, Math.max(0, item.duration - .001))
      film.volume = item.source / scale
    }
    if (voice) {
      voice.currentTime = from
      voice.volume = item.narration / scale
    }
    if (!playing) return
    let origin = performance.now()
    const tick = (now: number) => {
      if (!alive) return
      // When a real shot buffers, the title, countdown and voice wait with it.
      const elapsed = film ? Math.max(0, film.currentTime - offset) : from + (now - origin) / 1000
      if (film?.ended || elapsed >= item.duration) {
        move(item.end)
        if (item.end >= end) play(false)
        return
      }
      if (voice && Math.abs(voice.currentTime - elapsed) > .15 && elapsed < voice.duration) voice.currentTime = elapsed
      move(item.start + elapsed)
      handle = requestAnimationFrame(tick)
    }
    async function start() {
      if (film) {
        try { await film.play() } catch {
          if (alive) unavailable(footage)
          return
        }
      }
      if (!alive) return
      origin = performance.now()
      if (voice) void voice.play().catch(() => { if (alive) unavailable(speech) })
      handle = requestAnimationFrame(tick)
    }
    void start()
    return () => {
      alive = false
      cancelAnimationFrame(handle)
      film?.pause()
      voice?.pause()
    }
    // The cursor changes on each animation frame. Only an explicit seek or a
    // change of source / cut starts the media clocks again.
  }, [position, scope, seek, playing, footage, speech, sound, end, scale])

  if (!item) return <div className="pr-panel"><p>当前范围没有可预演片段。</p>
    <button className="vs-secondary" onClick={() => close(0, 0)}>返回剪辑台</button></div>
  const label = footage ? "原片" : frame ? last ? "尾帧" : "首帧" : "分镜文字"
  return <section className="pr-panel rp-player" aria-label="时间线预演">
    <div className="pr-row">
      <button className="vs-secondary" onClick={() => close(item.position, item.i)}><ArrowLeft size={14}/>返回剪辑台</button>
      <div className="rp-scope">
        <button aria-pressed={scope === "all"} onClick={() => switchTo("all")}>全片</button>
        <button aria-pressed={scope === "selection"} disabled={!all.some(r => selected.includes(r.i))}
          onClick={() => switchTo("selection")}>所选镜头</button>
        <button aria-pressed={typeof scope === "number"} onClick={() => switchTo(item.position)}>仅本段</button>
      </div>
    </div>
    <div className="rp-layout">
      <div className="rp-screen">
        <div className="rp-media" style={{opacity}}>
          {footage ? <video key={item.position} ref={video} aria-label="预演原片" src={footage} playsInline
            onWaiting={() => {buffering(item.position); audio.current?.pause()}}
            onPlaying={() => {
              buffering(undefined)
              const voice = audio.current
              if (voice && voice.paused && !voice.ended && playing) void voice.play().catch(() => {})
            }}
            muted={!sound || !item.source} preload="auto" onError={() => unavailable(footage)}/> :
            frame ? <img src={referenceUrl(p.id, frame)} alt={"预演" + label} onError={() => unavailable(frame)}/> :
            <div className="rp-copy"><Clapperboard size={28}/><strong>{item.title}</strong><p>{item.description}</p></div>}
        </div>
        <div className="rp-slate">第 {item.i} 镜 · {label}{!footage && " · " + (item.video ? "原片无法播放" : item.reason)}</div>
        {item.caption && <div className="rp-caption"><span>{item.caption}</span></div>}
        {speech && sound && <audio key={item.position} ref={audio} src={speech} preload="auto" onError={() => unavailable(speech)}/>}
        {sound && canPlayMusic && <MusicBed key={musicSrc} src={musicSrc} clock={all[item.position].start + local}
          level={music / scale * (1 - duck * .65)} playing={playing && !held} failed={() => unavailable(musicSrc)}/>}
      </div>
      <div className="rp-list" ref={playlist} aria-label="预演顺序">
        {rows.map((r, n) => <button key={r.position} aria-current={n === index} onClick={() => jump(r.start)}>
          <span>{String(n + 1).padStart(2, "0")}</span>
          <div><strong>第 {r.i} 镜 · {r.title}</strong>
            <small>{time(r.start)} · {r.duration}s · {r.video && !broken.includes(r.video) ? "原片" : r.first || r.last ? "参考帧" : "文字"}</small>
          </div>
        </button>)}
      </div>
    </div>
    <div className="rp-controls">
      <input type="range" aria-label="预演进度" min={0} max={end} step={.001} value={cursor}
        onChange={e => {play(false); jump(+e.target.value)}}/>
      <div className="pr-row">
        <button aria-label="上一段" disabled={!index} onClick={() => jump(rows[index-1].start)}><SkipBack/></button>
        <button className="rp-play" aria-label={playing ? "暂停预演" : cursor >= end ? "重新预演" : "播放预演"}
          onClick={() => {if (cursor >= end) jump(0); play(!playing)}}>
          {playing ? <Pause/> : cursor >= end ? <RotateCcw/> : <Play/>}
        </button>
        <button aria-label="下一段" disabled={index >= rows.length-1} onClick={() => jump(rows[index+1].start)}><SkipForward/></button>
        <output>{time(cursor)} / {time(end)}</output>
        <button aria-label="预演声音" aria-pressed={sound} onClick={() => listen(!sound)}>
          {sound ? <Volume2/> : <VolumeX/>}
        </button>
      </div>
    </div>
    <div className="pr-row">
      <b>第 {index + 1} / {rows.length} 段</b>
      {footage && <span>原片 {item.clipIn}–{+(item.clipIn + item.duration).toFixed(3)} 秒</span>}
      {item.caption && <span>{item.draftCaption ? "分镜文案" : "当前字幕"}</span>}
      {item.tooShort ? <span className="pr-warning">定版旁白超长，本段暂不播放旁白</span>
        : speech ? <span>定版旁白</span> : item.wav && <span className="pr-warning">旁白文件无法播放</span>}
      {music > 0 && (canPlayMusic
        ? <span>配乐 · {music}%{sound && duck > 0 ? " · 旁白时压低" : ""}</span>
        : <span className="pr-warning">{p.review.music_issue || "配乐无法播放，请检查文件"}</span>)}
    </div>
    <small>缺片用参考帧或文字占位。开启声音可听原声、定版旁白和配乐。预演按音量比例和旁白时长估算混音，最终效果以导出为准。不会生成媒体或改变验收状态。</small>
  </section>
}
