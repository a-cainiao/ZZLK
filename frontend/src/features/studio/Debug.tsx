import { useState } from "react"
import { ArrowRight, CirclePlay, Download } from "lucide-react"
import { textSteps, type ModelCall, type Preview, type Project, type Trace } from "./client"
import "./debug.css"

type Label = (key: string) => string
const json = (value: unknown) => JSON.stringify(value, null, 2) ?? "无"
const fields: Record<string, string> = {
  settings: "项目参数",
  memory: "项目记忆",
  assets: "素材库",
  asset_clips: "素材短片",
  locks: "镜头锁定",
  valid: "有效镜头",
}

export function ModelCalls({ calls, label }: { calls?: ModelCall[]; label: string }) {
  if (!calls?.length) return null
  const total = calls.every((r) => r.total_tokens != null)
    ? calls.reduce((n, r) => n + (r.total_tokens || 0), 0)
    : undefined
  return (
    <details className="vs-model-calls">
      <summary>
        {label} · {calls.length} 次文本调用{total != null && " · " + total + " tokens"}
      </summary>
      {calls.map((r, i) => (
        <div key={i}>
          {r.purpose} · {r.elapsed_ms} ms
          {r.failed && " · 请求失败"}
          {r.input_tokens != null && " · 输入 " + r.input_tokens}
          {r.output_tokens != null && " · 输出 " + r.output_tokens}
          {r.total_tokens == null && " · 未返回总用量"}
        </div>
      ))}
      <small>用量由供应商返回，实际费用请以供应商账单为准。</small>
    </details>
  )
}

function Changes({
  before,
  after,
  left,
  right,
}: {
  before: unknown
  after: unknown
  left: string
  right: string
}) {
  return (
    <div className="debug-diff">
      {[
        [left, json(before)],
        [right, json(after)],
      ].map(([title, value]) => (
        <div key={title}>
          <strong>{title}</strong>
          <pre>{value === "null" ? "暂无产物" : value}</pre>
        </div>
      ))}
    </div>
  )
}

export function Compare({
  source,
  project,
  label,
  back,
}: {
  source: Project
  project: Project
  label: Label
  back: () => void
}) {
  const parts = (p: Project): Record<string, unknown> => ({
    settings: p.settings,
    memory: p.memory,
    assets: p.assets,
    asset_clips: p.asset_clips,
    locks: p.locks,
    valid: p.valid,
    ...p.outputs,
  })
  const old = parts(source)
  const now = parts(project)
  const changed = [...new Set([...Object.keys(old), ...Object.keys(now)])].filter(
    (k) => json(old[k]) !== json(now[k])
  )
  const [key, select] = useState(changed[0])
  const selected = changed.includes(key) ? key : changed[0]
  return (
    <div className="vs-debug">
      <div className="vs-foot">
        <button className="vs-secondary" onClick={back}>
          返回版本历史
        </button>
        <span>
          v{source.revision} 与当前版本 v{project.revision} · {changed.length} 项变化
        </span>
      </div>
      {selected ? (
        <>
          <div className="debug-options">
            {changed.map((k) => (
              <button key={k} aria-pressed={selected === k} onClick={() => select(k)}>
                {fields[k] || label(k)}
              </button>
            ))}
          </div>
          <Changes
            before={old[selected]}
            after={now[selected]}
            left={"历史版本 v" + source.revision}
            right={"当前版本 v" + project.revision}
          />
        </>
      ) : (
        <p>这两个版本的参数、素材和步骤产物一致。</p>
      )}
    </div>
  )
}

export function StepTrace({
  data,
  label,
  retry,
  disabled,
}: {
  data: Trace
  label: Label
  retry: () => void
  disabled: boolean
}) {
  const [tab, choose] = useState("产物变化")
  const { entry } = data
  return (
    <div className="vs-debug">
      <div className="vs-summary">
        <strong>
          {label(entry.node)} · v{entry.revision}
        </strong>
        <span>
          {entry.model || (textSteps.includes(entry.node)
            ? data.use_llm ? "文本模型已启用" : "本地样稿 · 未调用文本模型"
            : "本地执行")} · {entry.duration_ms} ms
        </span>
      </div>
      <p className={entry.status === "failed" ? "vs-error" : "vs-reply"}>{entry.detail}</p>
      <ModelCalls calls={entry.calls} label="本步骤" />
      <div className="debug-options">
        {["产物变化", "调用输入", "项目参数"].map((t) => (
          <button key={t} aria-pressed={tab === t} onClick={() => choose(t)}>
            {t}
          </button>
        ))}
      </div>
      {tab === "产物变化" ? (
        <Changes before={data.before} after={data.after} left="执行前" right="本次返回" />
      ) : (
        <pre>
          {json(tab === "调用输入" ? { instruction: data.instruction, source_assets: data.source_assets, ...data.inputs } : data.settings)}
        </pre>
      )}
      <div className="vs-foot">
        <a
          href={"data:application/json;charset=utf-8," + encodeURIComponent(json(data))}
          download={entry.node + "-v" + entry.revision + ".json"}
        >
          <Download size={15} />
          导出调试记录
        </a>
        <button className="vs-primary" disabled={disabled} onClick={retry}>
          <CirclePlay size={15} />
          用当前输入重跑此步
        </button>
      </div>
    </div>
  )
}

export function PreviewImpact({ preview, label }: { preview: Preview; label: Label }) {
  const list = (items: Record<string, number[]>) =>
    Object.entries(items)
      .map(([key, ids]) => label(key) + (ids[0] === 0 ? "" : "（" + ids.join("、") + " 镜）"))
      .join("、")
  const changes = list(preview.replaced)
  const stale = list(preview.invalidated)
  if (!changes && !stale) return null
  return (
    <details className="vs-impact" open={!!stale}>
      <summary>
        <ArrowRight size={14} /> 执行影响 · 将替换 {Object.keys(preview.replaced).length} 步，
        {Object.keys(preview.invalidated).length} 步需更新
      </summary>
      {changes && <p>重跑并替换　{changes}</p>}
      {stale && <p>需要重新运行　{stale}</p>}
      <small>旧版本仍可在历史中查看和恢复。</small>
    </details>
  )
}
