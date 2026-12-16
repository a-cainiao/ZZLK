import { useRef, useState } from "react"
import { ArrowDown, ArrowUp, Download, Film, LoaderCircle, Music2, Plus, Subtitles, X } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, "")
const MiB = 1024 * 1024
type Cue = { start: number; end: number; text: string }
type Export = {
  video_url: string
  subtitle_url: string | null
  duration_seconds: number
  width: number
  height: number
  expires_in: number
}

export function LocalEdit({ subtitles }: { subtitles: Cue[] }) {
  const videoInput = useRef<HTMLInputElement>(null)
  const audioInput = useRef<HTMLInputElement>(null)
  const [clips, setClips] = useState<File[]>([])
  const [audio, setAudio] = useState<File>()
  const [offlineVoice, setOfflineVoice] = useState(false)
  const [cues, setCues] = useState(() => subtitles.map(({ start, end, text }) => ({ start, end, text })))
  const [useCues, setUseCues] = useState(cues.length > 0)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState("")
  const [output, setOutput] = useState<Export>()

  function changed() {
    setError("")
    setOutput(undefined)
  }

  function select(next: File[], track?: File) {
    changed()
    const files = track ? [...next, track] : next
    if (next.length > 60) return setError("最多选择 60 个视频片段。")
    if (next.some((file) => !/\.(mp4|mov|webm|mkv)$/i.test(file.name)))
      return setError("视频支持 MP4、MOV、WebM 和 MKV。")
    if (track && !/\.(mp3|wav|m4a|aac|flac|ogg)$/i.test(track.name))
      return setError("音轨支持 MP3、WAV、M4A、AAC、FLAC 和 OGG。")
    if (files.some((file) => !file.size || file.size > 256 * MiB))
      return setError("文件不能为空，单个文件不能超过 256 MiB。")
    if (files.reduce((sum, file) => sum + file.size, 0) > 512 * MiB)
      return setError("所有文件合计不能超过 512 MiB。")
    setClips(next)
    setAudio(track)
    if (track) setOfflineVoice(false)
  }

  function move(index: number, to: number) {
    const next = [...clips]
    next.splice(to, 0, ...next.splice(index, 1))
    select(next, audio)
  }

  function changeCues(next: Cue[]) {
    changed()
    setCues(next)
    setUseCues(next.length > 0)
    if (!next.length) setOfflineVoice(false)
  }

  async function render() {
    changed()
    if (
      useCues &&
      cues.some(
        (cue, i) =>
          !cue.text.trim() ||
          cue.start < (cues[i - 1]?.end ?? 0) ||
          cue.end <= cue.start ||
          cue.end > 1800 ||
          !Number.isFinite(cue.start + cue.end)
      )
    ) {
      return setError("请填写字幕正文，检查起止秒数并避免时间重叠。")
    }
    const form = new FormData()
    clips.forEach((clip) => form.append("clips", clip))
    if (audio) form.append("audio", audio)
    if (offlineVoice) form.append("offline_voice", "true")
    if (useCues) form.append("subtitles", JSON.stringify(cues))
    setWorking(true)
    try {
      const response = await fetch(base + "/studio/local-edit", { method: "POST", body: form })
      const result = await response.json().catch(() => null)
      if (!response.ok || !result?.video_url) {
        throw new Error(
          typeof result?.detail === "string" ? result.detail : "合成失败，请检查后端服务和文件大小。"
        )
      }
      setOutput(result)
    } catch (err) {
      setError(err instanceof Error ? err.message : "合成请求失败。")
    } finally {
      setWorking(false)
    }
  }

  return (
    <div className="min-w-0 space-y-3 text-sm">
      <fieldset disabled={working} className="max-h-[54vh] min-w-0 space-y-4 overflow-y-auto pr-1">
        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="font-medium">视频片段 · {clips.length} / 60</span>
            <Button type="button" size="sm" variant="outline" onClick={() => videoInput.current?.click()}>
              <Plus size={15} /> 添加视频
            </Button>
            <input
              ref={videoInput}
              hidden
              type="file"
              multiple
              accept=".mp4,.mov,.webm,.mkv"
              onChange={(e) => {
                if (e.target.files?.length) select([...clips, ...e.target.files], audio)
                e.target.value = ""
              }}
            />
          </div>
          {!clips.length && (
            <button
              type="button"
              onClick={() => videoInput.current?.click()}
              className="flex w-full flex-col items-center gap-2 rounded-lg border border-dashed bg-muted/30 py-5 hover:bg-muted/60"
            >
              <Film size={24} className="text-indigo-600" />
              <span>选择 MP4、MOV、WebM 或 MKV</span>
              <span className="text-xs text-muted-foreground">按列表顺序拼接，最长 30 分钟</span>
            </button>
          )}
          {clips.map((clip, i) => (
            <div key={i} className="flex items-center gap-2 rounded-md border px-2 py-1">
              <span className="text-xs tabular-nums text-muted-foreground">
                {String(i + 1).padStart(2, "0")}
              </span>
              <span title={clip.name} className="min-w-0 flex-1 truncate">
                {clip.name}
              </span>
              <span className="text-xs text-muted-foreground">{(clip.size / MiB).toFixed(1)} MiB</span>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7"
                disabled={!i}
                aria-label={`上移片段 ${i + 1}`}
                onClick={() => move(i, i - 1)}
              >
                <ArrowUp size={15} />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7"
                disabled={i === clips.length - 1}
                aria-label={`下移片段 ${i + 1}`}
                onClick={() => move(i, i + 1)}
              >
                <ArrowDown size={15} />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-7"
                aria-label={`移除片段 ${i + 1}`}
                onClick={() =>
                  select(
                    clips.filter((_, j) => i !== j),
                    audio
                  )
                }
              >
                <X size={15} />
              </Button>
            </div>
          ))}
          <p className="text-xs text-muted-foreground">
            单文件上限 256 MiB，合计 512 MiB。文件仅上传至当前后端处理。
          </p>
        </section>
        <div className="flex items-center gap-2 border-t pt-3">
          <Music2 size={16} className="shrink-0" />
          <span className="flex-1 truncate" title={audio?.name}>
            {audio?.name ?? (offlineVoice ? "离线旁白" : "保留视频原声")}
          </span>
          <input
            ref={audioInput}
            hidden
            type="file"
            accept=".mp3,.wav,.m4a,.aac,.flac,.ogg"
            onChange={(e) => {
              if (e.target.files?.[0]) select(clips, e.target.files[0])
              e.target.value = ""
            }}
          />
          <Button type="button" size="sm" variant="outline" onClick={() => audioInput.current?.click()}>
            替换音轨
          </Button>
          {audio && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-7"
              aria-label="移除替换音轨"
              onClick={() => select(clips)}
            >
              <X size={15} />
            </Button>
          )}
        </div>
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <input
            type="checkbox"
            checked={offlineVoice}
            disabled={!!audio || !useCues}
            onChange={(e) => {
              changed()
              setOfflineVoice(e.target.checked)
            }}
          />
          {audio
            ? "移除替换音轨后可使用离线配音"
            : useCues
              ? "按字幕时间离线配音，替换视频原声"
              : "添加并启用下方字幕后可离线配音"}
        </label>
        <details className="border-t pt-3">
          <summary className="cursor-pointer">
            <Subtitles className="mx-1 inline" size={16} /> 外挂字幕 · {useCues ? `${cues.length} 条` : "关闭"}
          </summary>
          <div className="space-y-2 pt-3">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={useCues}
                disabled={!cues.length}
                onChange={(e) => {
                  changed()
                  setUseCues(e.target.checked)
                  if (!e.target.checked) setOfflineVoice(false)
                }}
              />
              随成片导出 SRT，起止时间以秒为单位
            </label>
            {cues.map((cue, i) => (
              <div key={i} className="flex items-center gap-1">
                {(["start", "end"] as const).map((field) => (
                  <Input
                    key={field}
                    type="number"
                    step="0.1"
                    min={0}
                    max={1800}
                    className="w-16 px-1 text-xs"
                    aria-label={`字幕 ${i + 1} ${field === "start" ? "开始" : "结束"}秒数`}
                    value={Number.isFinite(cue[field]) ? cue[field] : ""}
                    onChange={(e) =>
                      changeCues(
                        cues.map((row, j) => (i === j ? { ...row, [field]: e.target.valueAsNumber } : row))
                      )
                    }
                  />
                ))}
                <Input
                  className="min-w-0 flex-1 px-2"
                  aria-label={`字幕 ${i + 1} 正文`}
                  placeholder="字幕正文"
                  maxLength={1000}
                  value={cue.text}
                  onChange={(e) =>
                    changeCues(cues.map((row, j) => (i === j ? { ...row, text: e.target.value } : row)))
                  }
                />
                <Button
                  type="button"
                  variant="ghost"
                  className="size-7"
                  size="icon"
                  aria-label={`删除字幕 ${i + 1}`}
                  onClick={() => changeCues(cues.filter((_, j) => i !== j))}
                >
                  <X size={15} />
                </Button>
              </div>
            ))}
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={cues.length >= 600}
              onClick={() => {
                const start = cues.at(-1)?.end ?? 0
                changeCues([...cues, { start, end: start + 3, text: "" }])
              }}
            >
              <Plus size={15} /> 添加字幕
            </Button>
          </div>
        </details>
      </fieldset>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {output && (
        <p role="status" className="text-xs text-muted-foreground">
          {output.width} × {output.height} · {output.duration_seconds.toFixed(1)} 秒 · 下载链接{" "}
          {output.expires_in / 60} 分钟内有效
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2 border-t pt-3">
        {output?.subtitle_url && (
          <Button asChild variant="outline">
            <a href={base + output.subtitle_url} download>
              <Download size={15} /> SRT
            </a>
          </Button>
        )}
        {output ? (
          <Button asChild>
            <a href={base + output.video_url} download>
              <Download size={15} /> 下载 MP4
            </a>
          </Button>
        ) : (
          <Button type="button" disabled={!clips.length || working} onClick={render}>
            {working ? (
              <>
                <LoaderCircle className="animate-spin" size={16} /> 正在上传并合成
              </>
            ) : (
              "合成 MP4"
            )}
          </Button>
        )}
      </div>
    </div>
  )
}
