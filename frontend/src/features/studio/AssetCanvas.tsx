import { useEffect, useState } from "react"
import { Background, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps, type XYPosition } from "@xyflow/react"
import { Clapperboard, FilePenLine, Plus, X } from "lucide-react"
import { AssetName, cardMatches } from "./AssetList"
import { AssetClipPanel } from "./AssetClipPanel"
import { Selections } from "./MaterialChoices"
import { CanvasTools } from "./Canvas"
import { call, type AssetCard, type ImportCandidates, type Project, type VideoCatalog, type VideoChoice } from "./client"
import "./asset-canvas.css"

const outputs = { script: "生成剧本", clip: "直接视频" }
type Output = keyof typeof outputs
type Matches = { card_ids: string[]; notes: string[] }
export type CanvasRequest = Matches & {
  output: Output; action: string; duration?: number; video_choice?: VideoChoice | null; video_budget_fen?: number | null
}
const targets = Object.keys(outputs) as Output[]
type Board = {
  cards: string[]
  script: string[]
  clip: string[]
  positions: Record<string, XYPosition>
  selected: Output
}
const maxInputs = 16
const targetColor = { script: "#6557db", clip: "#0f8a7a" }
type MaterialNode = Node<{
  card: AssetCard
  projectId: string
  board: Board
  toggle: (id: string, to: Output) => void
  remove: (id: string) => void
}, "material">
type OutputNode = Node<{
  to: Output
  count: number
  active: boolean
  select: (to: Output) => void
}, "destination">

function Material({ id, data }: NodeProps<MaterialNode>) {
  const { card, projectId, board, remove, toggle } = data
  return (
    <div className="ac-card">
      <div className="art-row">
        <AssetName projectId={projectId} card={card} />
        <button className="nodrag" aria-label={"移出画布 " + card.name} onClick={() => remove(id)}><X size={14} /></button>
      </div>
      <div className="ac-links nodrag">
        {targets.map((to) => {
          const linked = board[to].includes(id)
          return <button key={to} data-to={to} aria-pressed={linked}
            aria-label={card.name + (linked ? " 断开" : " 连接") + outputs[to]}
            onClick={() => toggle(id, to)}>
            {linked ? "✓ " : "＋ "}{to === "script" ? "剧本" : "视频"}
          </button>
        })}
      </div>
      <Handle position={Position.Right} type="source" />
    </div>
  )
}
function Destination({ data: { to, count, active, select } }: NodeProps<OutputNode>) {
  const Icon = to === "script" ? FilePenLine : Clapperboard
  return (
    <div className="ac-target" data-to={to} data-active={active}>
      <Handle position={Position.Left} type="target" />
      <button className="nodrag" onClick={() => select(to)}>
        <Icon size={20} />
        <span><b>{outputs[to]}</b><small>已连接 {count} 项</small></span>
      </button>
    </div>
  )
}
const nodeTypes = { material: Material, destination: Destination }

function readBoard(key: string, library: AssetCard[], add?: string): Board {
  let saved: Partial<Board> = {}
  try { saved = JSON.parse(localStorage.getItem(key) || "{}") || {} } catch { /* reset invalid layout */ }
  const keep = (ids: unknown, valid: string[]) =>
    Array.isArray(ids) ? Array.from(new Set<string>(ids.filter((id) => valid.includes(id)))).slice(0, maxInputs) : []
  const cards = keep(saved.cards, library.map((card) => card.id))
  if (add && library.some((card) => card.id === add) && !cards.includes(add) && cards.length < maxInputs) cards.push(add)
  const positions: Record<string, XYPosition> = {}
  for (const id of [...cards, ...targets]) {
    const point = saved.positions?.[id]
    if (point && Number.isFinite(point.x) && Number.isFinite(point.y)) positions[id] = point
  }
  return { cards, positions, script: keep(saved.script, cards), clip: keep(saved.clip, cards),
    selected: saved.selected === "clip" ? "clip" : "script" }
}

function connectMatches(board: Board, ids: string[], selected: Output) {
  const cards = Array.from(new Set([...board.cards, ...ids]))
  // A match starts a new selection for this output only. Do not silently
  // include previously connected extras or remove the other output's links.
  if (cards.length > maxInputs) return { ...board, selected, [selected]: [] }
  return { ...board, selected, cards, [selected]: ids }
}

type Props = {
  project: Project
  add?: string
  request?: CanvasRequest
  disabled: boolean
  modelsRevision: string
  video?: VideoCatalog
  useLLM: boolean
  update: (project: Project) => void
  onImport: ImportCandidates
  match: () => void
  library: () => void
  write: (ids: string[], instruction: string) => void
}

export function AssetCanvas({ project, add, request, disabled, modelsRevision, video, useLLM, update, library, write,
  onImport, match: matchClips }: Props) {
  const storage = "studio.materials." + project.id
  const available = project.assets.filter((c) => c.locked)
  const [board, set] = useState(() => {
    const saved = readBoard(storage, available, add)
    if (!request) return saved
    if (!request.action && !request.card_ids.length) return { ...saved, selected: request.output }
    return connectMatches(saved, request.card_ids, request.output)
  })
  const [duration, chooseDuration] = useState(() => {
    if (request?.duration) return request.duration
    try {
      const value = Number(sessionStorage.getItem(storage + ".duration"))
      if (Number.isInteger(value) && value >= 4 && value <= 15) return value
    } catch { /* private browsing */ }
    return Math.min(15, Math.max(4, project.settings.duration_seconds))
  })
  const [clipChoice, setClipChoice] = useState<VideoChoice | null>(request?.video_choice ?? null)
  const [search, filter] = useState("")
  const [texts, change] = useState(() => {
    const saved: Partial<Record<Output, string>> = {}
    try {
      for (const to of targets) saved[to] = sessionStorage.getItem(storage + "." + to) ?? undefined
      saved[board.selected] ??= sessionStorage.getItem(storage) ?? undefined
    } catch { /* private browsing */ }
    if (request?.action) saved[request.output] = request.action
    saved[board.selected] ??= project.settings.user_request
    return saved
  })
  const [warning, alert] = useState(() => request?.card_ids.length && request.card_ids.length !== board[request.output].length
    ? "画布最多放置 16 项，请移出部分素材后重新匹配。" : request?.notes.join("。") || "")
  const [matching, wait] = useState(false)
  const { cards, positions, selected } = board
  const action = texts[selected] ?? texts[selected === "script" ? "clip" : "script"] ?? ""
  const linked = board[selected]
  const byId = new Map(available.map((c) => [c.id, c]))
  const results = available.filter((card) => cardMatches(card, search))
  const missing = linked.some((id) => !byId.has(id))
  const roles = linked.map((id) => byId.get(id)?.character_id).filter(Boolean)
  const duplicate = new Set(roles).size !== roles.length
  const blocked = disabled || matching || duplicate || missing || !linked.length || !action.trim() || action.length > 1600
  useEffect(() => {
    try { localStorage.setItem(storage, JSON.stringify(board)) } catch { alert("浏览器无法保存布局，关闭后将丢失连线。") }
  }, [storage, board])
  useEffect(() => {
    try { sessionStorage.setItem(storage + "." + selected, action) } catch { /* private browsing */ }
  }, [storage, selected, action])
  useEffect(() => {
    try { sessionStorage.setItem(storage + ".duration", String(duration)) } catch { /* private browsing */ }
  }, [storage, duration])

  function place(id: string) {
    if (cards.includes(id)) return
    if (cards.length === maxInputs) return alert("画布最多放置 16 项，请先移出一项。")
    alert("")
    set({ ...board, cards: [...cards, id] })
  }
  function remove(id: string) {
    const without = (ids: string[]) => ids.filter((item) => item !== id)
    const next = { ...positions }
    delete next[id]
    set({ ...board, positions: next, cards: without(cards), script: without(board.script), clip: without(board.clip) })
    alert("")
  }
  function select(to: Output) {
    if (selected !== to) alert("")
    set({ ...board, selected: to })
  }
  async function match() {
    if (matching || !action.trim()) return
    wait(true)
    try {
      const result = await call<Matches>("/projects/" + project.id + "/assets/match", {
        revision: project.revision, action: action.trim(),
      })
      const next = connectMatches(board, result.card_ids, selected)
      set(next)
      if (!result.card_ids.length) return alert(result.notes.join("。") + " 当前目标未连接素材。")
      if (!next[selected].length) return alert("画布最多放置 16 项，请先移出部分素材。")
      alert(result.notes.join("。") || "已按描述连接 " + result.card_ids.length + " 项，未调用模型。")
    } catch (e) {
      alert(e instanceof Error ? e.message : "匹配失败，请重新打开画布。")
    } finally {
      wait(false)
    }
  }
  function toggle(id: string, to: Output) {
    if (!cards.includes(id) || !targets.includes(to)) return
    const ids = board[to]
    set({ ...board, selected: to, [to]: ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id] })
  }

  const columns = Math.max(1, Math.ceil(cards.length / 5))
  const rows = Math.max(2, Math.ceil(cards.length / columns))
  const nodes: Array<MaterialNode | OutputNode> = []
  cards.forEach((id, i) => {
    const card = byId.get(id)
    if (!card) return
    nodes.push({ id, type: "material", width: 206, height: 94, measured: { width: 206, height: 94 },
      position: positions[id] || { x: Math.floor(i / rows) * 255, y: (i % rows) * 116 },
      data: { card, projectId: project.id, board, remove, toggle } })
  })
  targets.forEach((to, i) => nodes.push({
    id: to, type: "destination", width: 155, height: 80, measured: { width: 155, height: 80 },
    position: positions[to] || { x: columns * 255 + 82, y: (rows - 1) * 58 + (i ? 72 : -58) },
    data: { to, count: board[to].length, active: to === selected, select },
  }))
  const edges: Edge[] = targets.flatMap((to) => board[to].map((id) => ({
    id: id + "-" + to, source: id, target: to,
    style: { stroke: targetColor[to], strokeWidth: selected === to ? 2.2 : 1.6, opacity: selected === to ? 1 : 0.55 },
    markerEnd: { type: MarkerType.ArrowClosed, color: targetColor[to] },
  })))

  return (
    <div className="asset-canvas" inert={matching}>
      <aside>
        <div className="ac-heading"><b>素材库 · {available.length}</b>
          <button onClick={library}>管理素材</button></div>
        <input className="art-search" placeholder="搜索名称、别名或造型" value={search} onChange={(e) => filter(e.target.value)} />
        <div className="ac-list">
          {results.map((card) => <button key={card.id} className="art-row"
            title={card.aliases?.join("、") || card.name}
            aria-label={"放置 " + card.name + (card.look ? " " + card.look : "")}
            disabled={cards.includes(card.id)} onClick={() => place(card.id)}>
            <AssetName projectId={project.id} card={card} />
            {cards.includes(card.id) ? "✓" : <Plus size={16} />}
          </button>)}
          {!results.length && <small>{available.length ? "未找到素材" : "在素材库中锁定角色、场景或道具后，就可以添加到这里。"}</small>}
        </div>
      </aside>
      <div className="ac-center">
        <div className="ac-heading">
          <small>点击素材放置，拖动圆点连线。点击连线可断开。</small>
          <button disabled={!cards.length} onClick={() => set({ ...board, positions: {}, cards: [], script: [], clip: [] })}>清空画布</button>
        </div>
        <div className="ac-graph">
          <ReactFlow<MaterialNode | OutputNode> nodes={nodes} edges={edges} nodeTypes={nodeTypes}
            fitView minZoom={0.18} maxZoom={2} deleteKeyCode={null} nodesFocusable={false}
            zoomOnDoubleClick={false} selectNodesOnDrag={false}
            onNodesChange={(changes) => {
              const moves = changes.getByType("position")
              if (!moves.length) return
              set((prev) => {
                const layout = { ...prev.positions }
                for (const move of moves) if (move.position) layout[move.id] = move.position
                return { ...prev, positions: layout }
              })
            }}
            onConnect={({ source, target }) => {
              if (targets.includes(target as Output) && !board[target as Output].includes(source))
                toggle(source, target as Output)
            }}
            onEdgeClick={(_, edge) => toggle(edge.source, edge.target as Output)}>
            <Background color="#c8cfe3" gap={18} />
            <CanvasTools count={nodes.length} reset={() => set({ ...board, positions: {} })} />
          </ReactFlow>
        </div>
      </div>
      <section className="ac-settings">
        <div className="art-kinds">
          {targets.map((to) => <button aria-pressed={selected === to} key={to} onClick={() => select(to)}>{outputs[to]}</button>)}
        </div>
        <div className="ac-heading">
          <b>已连接 {linked.length} 项</b>
          <button disabled={!cards.length || linked.length === cards.length} onClick={() => set({ ...board, [selected]: cards })}>连接画布全部</button>
        </div>
        <div className="ac-inputs">
          {linked.map((id) => {
            const card = byId.get(id)
            return <button key={id} onClick={() => toggle(id, selected)}>
              {card ? [card.name, card.look, "v" + card.version].filter(Boolean).join(" · ") : "已失效"}<X size={12} />
            </button>
          })}
          {!linked.length && <small>请在画布连接到「{outputs[selected]}」。仅使用连入此项的素材作为创作输入。</small>}
        </div>
        {duplicate && <p className="vs-error">同一角色请选择一个造型。</p>}
        {missing && <p className="vs-error">有关联素材已失效，请重新放置。</p>}
        <label className="vs-field">创作内容
          <textarea rows={4} value={action} maxLength={1600} disabled={matching} onChange={(e) => {
            change({ ...texts, [selected]: e.target.value })
            alert("")
          }}
            placeholder="例如，男女主在老宅庭院相遇，切磋后相视一笑" />
        </label>
        <div className="ac-heading">
          <button onClick={match} disabled={matching || disabled || !action.trim() || action.length > 1600}>
            {matching ? "正在匹配…" : "按描述连线"}
          </button>
          <small>替换当前目标的连线</small>
        </div>
        {action.length > 1600 && <small role="alert">创作内容请精简到 1600 字以内。</small>}
        {warning && <small role="status">{warning}</small>}
        <Selections project={project} disabled={disabled || matching} update={update} blocked={blocked}
          current={{card_ids: linked, action, output: selected, duration, video_choice: clipChoice}}
          load={s => {
            const next = connectMatches(board, s.card_ids, s.output)
            if (next[s.output].length !== s.card_ids.length) {
              alert("画布最多 16 项，请移除未使用的素材后再载入。")
              return
            }
            set(next)
            change({...texts, [s.output]: s.action})
            chooseDuration(s.duration)
            setClipChoice(s.video_choice ?? null)
            alert("")
          }}/>
        {selected === "script" ? <>
          <small>{useLLM ? "真实文本 · 可能计费" : "本地样稿"} · 仅向编剧提供素材文字。重写策划、大纲和剧本，原有下游结果将待更新。项目参数保留。</small>
          <button className="vs-primary" disabled={blocked} onClick={() => write(linked, action.trim())}>
            <FilePenLine size={15} />预览剧本计划
          </button>
        </> :
          <AssetClipPanel project={project} modelsRevision={modelsRevision} ids={linked} action={action}
            onImport={onImport} match={matchClips}
            catalog={video} choice={clipChoice} change={setClipChoice} budget={request?.video_budget_fen}
            duration={duration} choose={chooseDuration} disabled={disabled || matching} invalidSelection={blocked} update={update} />}
      </section>
    </div>
  )
}
