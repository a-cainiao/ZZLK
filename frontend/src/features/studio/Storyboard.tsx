import { useRef, useState } from "react"
import { AudioLines, Captions, ChevronLeft, ChevronRight, Clapperboard, Clock3, Save } from "lucide-react"
import type { FrameMode, FrameOverrides, FrameStrategy, Project, Shot } from "./client"
import { apiBase, audioLabels } from "./client"
import { frameLabels, frameOverride, InputImages, StrategyOptions } from "./FrameStrategy"
import "./storyboard.css"

type Props = {
  project: Project
  onEdit: (value: unknown, strategy: FrameStrategy, overrides: FrameOverrides) => Promise<Project>
  disabled: boolean
  initialShot?: number
  onSpeak: (i: number) => void
  onVideo?: (i: number) => void
}
type Scene = Shot & {
  shot_type?: string
  camera_movement?: string
  visual_action?: string
  ai_visual_prompt?: string
  dialogue_or_voiceover?: string
  caption?: string
  sfx?: string
}
const pad = (value: number) => String(value).padStart(2, "0")
function timestamp(seconds: number) {
  return pad(Math.floor(seconds / 60)) + ":" + pad(seconds % 60)
}

export function Storyboard({ project, onEdit, disabled, initialShot, onSpeak, onVideo }: Props) {
  const [original, setOriginal] = useState<Scene[]>(project.outputs.storyboard ?? [])
  const [scenes, setScenes] = useState(original)
  const [strategy, setStrategy] = useState(project.settings.frame_mode)
  const [overrides, setOverrides] = useState<FrameOverrides>(project.settings.frame_overrides || {})
  const [index, setIndex] = useState(initialShot ? initialShot - 1 : 0)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const [saved, setSaved] = useState(false)
  const clips = useRef<(HTMLButtonElement | null)[]>([])
  const current = scenes[index]
  if (!current) return <p>请先完成分镜设计，再编辑镜头和时间线。</p>
  const projectUrl = apiBase + "/projects/" + project.id
  const audioMode = project.settings.audio_mode ?? (project.settings.voiceover ? "narration" : "source")
  const narration = audioMode === "narration"
  const audioTrack = audioMode === "music"
    ? audioLabels.music + " · " + (project.settings.music_name || (project.settings.music_key ? "已导入" : "待导入音乐"))
    : audioLabels[audioMode]
  const voice =
    project.valid.voiceover?.includes(current.scene_index) &&
    project.outputs.voiceover?.find((s) => s.scene_index === current.scene_index)?.audio_url
  const wav =
    voice && voice.startsWith("studio-speech://")
      ? projectUrl + "/media/" + voice.slice("studio-speech://".length)
      : ""

  const target = project.settings.duration_seconds
  const invalid = scenes.find((s) => !Number.isInteger(s.duration) || s.duration < 1 || s.duration > 60)
  const times = [0]
  for (const { duration } of scenes) {
    const length = Number.isInteger(duration) && duration >= 1 && duration <= 60 ? duration : 0
    times.push(times[times.length - 1] + length)
  }
  const total = times[scenes.length]
  const difference = total - target
  const currentDesign = project.shot_design?.find((row) => row.scene_index === current.scene_index)
  const choices = project.shot_design || []
  const elements = project.element_catalog || []
  const picked = current.element_ids ?? currentDesign?.suggested ?? []
  const resolved = (i: number): FrameMode => overrides[i] ||
    (strategy === "auto" ? choices.find((row) => row.scene_index === i)?.recommended || "first_frame_only" : strategy)
  const count = scenes.reduce((n, s) => n + (resolved(s.scene_index) === "first_frame_only" ? 1 : 2), 0)
  const suggestedCount = choices.reduce((n, row) => n + (row.recommended === "first_last_frame" ? 2 : 1), 0)
  const sameAsSuggested = choices.every((row) => row.recommended === resolved(row.scene_index))
  const scopeChanged = JSON.stringify(current) !== JSON.stringify(original[index])
  const locked = project.assets.filter((card) => card.locked &&
    (currentDesign?.asset_ids?.includes(card.id) ?? (!card.scene_indexes.length || card.scene_indexes.includes(current.scene_index))))
  const changed = scenes.filter((s, i) => JSON.stringify(s) !== JSON.stringify(original[i]) ||
    overrides[s.scene_index] !== project.settings.frame_overrides?.[s.scene_index]).length
  const dirty = changed > 0 || strategy !== project.settings.frame_mode
  const outdated = JSON.stringify(project.outputs.storyboard) !== JSON.stringify(original)
  const busy = disabled || saving
  const warning =
    project.status.storyboard === "stale" || outdated
      ? "分镜版本已变化，请重新打开最新分镜。"
      : invalid
        ? "第 " + invalid.scene_index + " 镜的时长应为 1 至 60 的整数秒。"
        : difference
          ? (difference > 0 ? "需缩短 " : "需增加 ") + Math.abs(difference) + " 秒以匹配目标时长。"
          : ""

  function choose(i: number) {
    setIndex(i)
    clips.current[i]?.scrollIntoView({ inline: "nearest", block: "nearest" })
  }
  function edit(patch: Partial<Scene>) {
    setSaved(false)
    setError("")
    setScenes((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  }
  async function save() {
    if (busy || warning || !dirty) return
    setSaving(true)
    setError("")
    try {
      const updated = await onEdit(scenes, strategy, overrides)
      const rows = updated.outputs.storyboard || scenes
      setOriginal(rows)
      setScenes(rows)
      setSaved(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : "分镜保存失败，请重试。")
    } finally {
      setSaving(false)
    }
  }
  return (
    <div className="sb-editor">
      <div className="sb-summary">
        <strong>{scenes.length} 个镜头</strong>
        {onVideo && <button className="vc-link" disabled={busy || dirty} title={dirty ? "请先保存分镜修改" : "可对多个镜头设置模型和清晰度"}
          onClick={() => onVideo(current.scene_index)}>视频规格</button>}
        <span>按分镜预览 · {audioLabels[audioMode]}</span>
        {project.status.subtitles === "success" && project.outputs.subtitles?.some((c) => c.text.trim()) && (
          <a href={projectUrl + "/subtitles.srt"} download={project.title + ".srt"}>
            下载 SRT
          </a>
        )}
        <b data-invalid={!!invalid || !!difference}>
          <Clock3 size={14} />
          {invalid ? "—" : total} / {target} 秒
        </b>
      </div>
      <div className="sb-tracks" aria-label="模拟剪辑时间线">
        <div className="sb-labels">
          <span>时间</span>
          <span>
            <Clapperboard />
            画面
          </span>
          <span>
            <AudioLines />
            {narration ? "配音" : "音轨"}
          </span>
          <span>
            <Captions />
            字幕
          </span>
        </div>
        <div className="sb-scroll">
          <div
            className="sb-clips"
            style={{
              gridTemplateColumns: scenes
                .map((_, i) => "minmax(0," + (times[i + 1] - times[i] || 1) + "fr)")
                .join(" "),
              minWidth: Math.max(100 * scenes.length, 24 * total),
            }}
          >
            {scenes.map((scene, i) => {
              const voice = narration ? scene.dialogue_or_voiceover : ""
              const sound = narration ? voice || "无旁白" : audioTrack
              const caption = scene.caption || voice
              return (
                <button
                  key={scene.scene_index}
                  type="button"
                  ref={(el) => {
                    clips.current[i] = el
                  }}
                  aria-pressed={index === i}
                  aria-label={`第 ${scene.scene_index} 镜，${scene.title}，${scene.duration} 秒`}
                  title={`${scene.title} · ${timestamp(times[i])} – ${timestamp(times[i + 1])}`}
                  onClick={() => choose(i)}
                >
                  <span className="sb-time">
                    {timestamp(times[i])}
                    {choices.length > 0 && <em>{frameLabels[resolved(scene.scene_index)]}</em>}
                  </span>
                  <span className="sb-picture">
                    <b>{pad(scene.scene_index)}</b>
                    {scene.title || scene.shot_type || "镜头"}
                  </span>
                  <span className="sb-voice" title={sound}>
                    {sound}
                  </span>
                  <span className="sb-caption" title={caption || "无字幕"}>
                    {caption || "无字幕"}
                  </span>
                </button>
              )
            })}
          </div>
        </div>
      </div>
      <div className="sb-navigation">
        <button type="button" title="上一镜" disabled={!index} onClick={() => choose(index - 1)}>
          <ChevronLeft size={15} />
        </button>
        <select aria-label="选择分镜" value={index} onChange={(event) => choose(Number(event.target.value))}>
          {scenes.map((scene, i) => (
            <option key={scene.scene_index} value={i}>
              第 {scene.scene_index} 镜
            </option>
          ))}
        </select>
        <button
          type="button"
          title="下一镜"
          disabled={index === scenes.length - 1}
          onClick={() => choose(index + 1)}
        >
          <ChevronRight size={15} />
        </button>
        <span>
          {timestamp(times[index])} – {timestamp(times[index + 1])}
        </span>
        <span>{project.settings.ratio}</span>
      </div>
      {narration && (
        <div className="sb-speech">
          <button
            className="vs-secondary"
            disabled={busy || dirty || !!warning || !current.dialogue_or_voiceover?.trim()}
            onClick={() => onSpeak(current.scene_index)}
          >
            第 {current.scene_index} 镜离线配音
          </button>
          {wav && !dirty ? (
            <>
              <audio controls preload="metadata" src={wav} />
              <a href={wav} download={"镜头" + current.scene_index + ".wav"}>
                下载 WAV
              </a>
            </>
          ) : (
            <span>{dirty ? "保存修改后可生成新配音" : "使用本机语音包，可独立试听当前镜头"}</span>
          )}
        </div>
      )}
      {currentDesign && (
        <fieldset className="sb-design" disabled={busy || outdated}>
          <div className="sb-strategy">
            <label>
              项目参考帧
              <select value={strategy} onChange={(e) => {
                setSaved(false)
                setStrategy(e.target.value as FrameStrategy)
              }}>
                <StrategyOptions auto />
              </select>
            </label>
            <label>
              第 {current.scene_index} 镜
              <select aria-label="当前镜头参考帧" value={overrides[current.scene_index] || ""} onChange={(e) => {
                setSaved(false)
                setOverrides(frameOverride(overrides, current.scene_index, e.target.value))
              }}>
                <option value="">跟随项目</option>
                <StrategyOptions auto={false} />
              </select>
            </label>
            <b>全片 {count} 张</b>
            {!sameAsSuggested && (
              <button type="button" onClick={() => {
                setStrategy("auto")
                setOverrides({})
                setSaved(false)
              }}>全片采用建议 · {suggestedCount} 张</button>
            )}
            {Object.keys(overrides).length > 0 && (
              <button onClick={() => { setOverrides({}); setSaved(false) }}>清除单镜指定</button>
            )}
          </div>
          <p>
            {resolved(current.scene_index) === currentDesign.recommended
              ? "建议" + frameLabels[currentDesign.recommended]
              : "本镜" + frameLabels[resolved(current.scene_index)] + " · 建议" + frameLabels[currentDesign.recommended]}
            ，{currentDesign.advice.replace(/[。！]$/, "")}。保存设置不会生成图片。
          </p>
          <details className="sb-intents">
            <summary>编辑起止画面与动作</summary>
            <p>有基准图时，单独生图优先使用对应的起止状态。请写清主体、数量、构图和动作进度。填写尾帧状态不会强制生成第二张图。</p>
            {index > 0 && scenes[index - 1].last_frame_intent && (
              <p><b>上一镜结束</b>{scenes[index - 1].last_frame_intent}</p>
            )}
            <div className="sb-states">
              <label className="vs-field">首帧状态
                <textarea rows={3} value={current.first_frame_intent || ""} placeholder={current.description}
                  onChange={(e) => edit({ first_frame_intent: e.target.value })} />
              </label>
              <label className="vs-field">帧间动作
                <textarea rows={3} value={current.motion_between_frames || ""} placeholder={current.visual_action || current.description}
                  onChange={(e) => edit({ motion_between_frames: e.target.value })} />
              </label>
              <label className="vs-field">尾帧状态
                <textarea rows={3} value={current.last_frame_intent || ""} placeholder="未限定"
                  onChange={(e) => edit({ last_frame_intent: e.target.value })} />
              </label>
            </div>
            {scenes[index + 1]?.first_frame_intent && (
              <p><b>下一镜开始</b>{scenes[index + 1].first_frame_intent}</p>
            )}
          </details>
          <div className="sb-elements">
            <strong>本镜要素</strong>
            {elements.map((element) => (
              <button key={element.id} aria-pressed={picked.includes(element.id)}
                title={element.description || element.name} type="button" onClick={() => {
                  edit({ element_ids: picked.includes(element.id) ? picked.filter((id) => id !== element.id)
                    : [...picked, element.id] })
                }}>{element.name}</button>
            ))}
            {current.element_ids != null && (
              <button className="sb-auto" onClick={() => edit({ element_ids: null })}>恢复文字匹配</button>
            )}
            {!elements.length && <span>尚未提取到要素</span>}
          </div>
          <p>
            {current.element_ids == null ? "已按画面文字匹配，请核对。" : "已按本镜清单指定。"}
            {picked.length ? "选中的要素将写入参考图提示词。" : "本镜暂未关联提取要素。"}
            {scopeChanged ? "保存后会重新匹配素材。" : !!locked.length &&
              "本镜使用锁定素材 · " + locked.map((c) => c.name + " v" + c.version).join("、")}
            {!scopeChanged && currentDesign?.binding_issues?.join("，")}
          </p>
          {!scopeChanged && currentDesign && <InputImages row={currentDesign} projectId={project.id} />}
        </fieldset>
      )}
      <fieldset className="sb-form" disabled={busy || outdated || project.status.storyboard === "stale"}>
        <label>
          镜头标题
          <input value={current.title} onChange={(e) => edit({ title: e.target.value })} />
        </label>
        <label>
          时长（秒）
          <input
            type="number"
            min={1}
            max={60}
            step={1}
            value={Number.isFinite(current.duration) ? current.duration : ""}
            aria-invalid={invalid?.scene_index === current.scene_index}
            onChange={(e) => edit({ duration: e.target.valueAsNumber })}
          />
        </label>
        <label>
          景别
          <input value={current.shot_type ?? ""} onChange={(e) => edit({ shot_type: e.target.value })} />
        </label>
        <label>
          运镜
          <input
            value={current.camera_movement ?? ""}
            onChange={(e) => edit({ camera_movement: e.target.value })}
          />
        </label>
        <label className="sb-wide">
          画面描述
          <textarea
            rows={3}
            value={current.description}
            onChange={(e) => {
              const description = e.target.value
              edit({
                description,
                ...(current.visual_action === current.description ? { visual_action: description } : {}),
                ...(current.ai_visual_prompt === current.description ? { ai_visual_prompt: description } : {}),
              })
            }}
          />
        </label>
        <label className="sb-wide">
          画面提示词
          <textarea
            rows={3}
            value={current.ai_visual_prompt ?? ""}
            onChange={(e) => edit({ ai_visual_prompt: e.target.value })}
          />
        </label>
        <label className="sb-wide">
          台词与旁白{!narration && "（不参与当前音轨）"}
          <textarea
            rows={2}
            value={current.dialogue_or_voiceover ?? ""}
            onChange={(e) => edit({ dialogue_or_voiceover: e.target.value })}
          />
        </label>
        <label className="sb-wide">
          字幕
          <textarea
            rows={2}
            value={current.caption ?? ""}
            placeholder={narration ? "留空时使用旁白" : "填写字幕正文"}
            onChange={(e) => edit({ caption: e.target.value })}
          />
        </label>
      </fieldset>
      <div className="sb-actions">
        {error || warning ? (
          <span role="alert">{error || warning}</span>
        ) : (
          <span role="status">
            {saved && !dirty
              ? "分镜已保存"
              : dirty
                ? changed ? `已修改 ${changed} 镜，保存后相关下游步骤需更新。` : "参考帧策略已修改，等待保存。"
                : "选择任意轨道的片段编辑对应镜头。"}
          </span>
        )}
        <button type="button" className="vs-primary" disabled={busy || !!warning || !dirty} onClick={save}>
          <Save size={15} />
          {saving ? "正在保存" : "保存分镜"}
        </button>
      </div>
    </div>
  )
}
