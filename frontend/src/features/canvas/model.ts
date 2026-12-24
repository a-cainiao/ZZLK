import type { Viewport, XYPosition } from "@xyflow/react"
import { apiBase, call, type VideoChoice } from "../studio/client"

export type Kind = "text" | "image" | "video"
export type MediaKind = Exclude<Kind, "text">
export type Ratio = "16:9" | "9:16" | "1:1"
export type InputMode = "first_frame_only" | "first_last_frame" | "reference_image"
export type Point = XYPosition
export type LocalTarget = {
  id:string; name:string; kind:MediaKind; needs_image:boolean; version:number; steps:number
  frames:number|null; fps:number|null; models:string[]
}
export type Tool = {
  id: string; label: string; version: number; category: string; description: string
  inputs: Partial<Record<Kind, number>>; output: Kind; executor: string; unavailable: string
  parameters: Record<string, {type: string; title: string; minimum?: number; maximum?: number; exclusiveMaximum?: number
    default: number | string; maxLength?: number; enum?: string[]}>
  transport: "server" | "browser.frames" | "browser.still"
  editor: string
  readonly?: boolean
  targets?: LocalTarget[]; target_issue?: string
}
export type Tools = Record<string, Tool>
export type Card = {
  id: string
  tool: string
  tool_version: number
  params: Record<string, number|string>
  title: string
  kind: Kind
  prompt: string
  asset_id: string | null
  ratio: Ratio
  mode: InputMode
  duration: number
  video_choice: VideoChoice | null
  group: string | null
}
export type Wire = { source: string; target: string; asset_id: string | null }
export type DraftCut = { id: string; asset_id: string; offset: number; duration: number }
type Fragment = {title: string; nodes: Card[]; edges: Wire[]; groups: Record<string, string>}
export type WorkflowTemplate = Fragment & {id:string; positions:Record<string,Point>}
export type Graph = Fragment & {
  schema_version: 1; cuts: DraftCut[]; templates: WorkflowTemplate[]
}
export type Layout = { positions: Record<string, Point>; viewport: Viewport | null; collapsed_groups?: string[] }
export type Frame = { document: Graph; layout: Layout }
export type Revision = { revision: number; layout_revision: number }
export type Asset = {
  tool: string; params: Card["params"]
  id: string; node_id: string; name: string; kind: MediaKind; created: string
  origin: "mock" | "generated" | "uploaded" | "studio" | "local"; key: string; sha256: string
  size: string; prompt: string; inputs: string[]; model: string; resolution: string
  ratio: Ratio | null; duration: number | null; mode: InputMode | null
}
export type Run = {
  id: string; node_id: string; name: string; kind: MediaKind; status: "success" | "running" | "failed"
  real: number; detail: string; created: string; revision: number; tool: string
  target?: string; recoverable?: number; tool_version?: number
}
export type History = { assets: Asset[]; runs: Run[] }
export type Snapshot = Frame & Revision & History & { project: string; project_revision: number }
export type RunRequest = { request_id: string; node_id: string; revision: number; real: boolean }
type Budget = { limits: Record<string, number | null>; used: Record<string, number> }
export type Preview = RunRequest & {
  params: Card["params"]; fps: number | null
  target: LocalTarget | null
  kind: MediaKind; name: string; tool: string; mode: InputMode; ratio: Ratio; duration: number | null
  estimate: { estimated_fen: number | null; price_date: string } | null
  inputs: string[]; model: string; prompt: string; resolution: string; budget_fen: number | null
  budgets: Record<string, Budget>; errors: string[]; models_revision: string; confirmation: string
}
export type Recent = { id: string; title: string; count: number; updated: string }
export type Source = { name: string; kind: MediaKind; key: string }
export const labels = { text: "文本", image: "图片", video: "视频" }
export const modes = { first_frame_only: "首帧", first_last_frame: "首尾帧", reference_image: "多图参考" }
export const origins = { uploaded: "本地上传", generated: "模型生成", mock: "模拟占位", studio: "工作台素材", local: "本地处理" }
export const canvasPath = (project: string) => "/projects/" + project + "/canvas"
export const assetUrl = (project: string, asset: Asset) => apiBase + canvasPath(project) + "/media/" + asset.id
export const assetName = (asset: Asset) => asset.name.replace(/\.[^.]{1,5}$/, "") + "." + asset.key.split(".").pop()
export const edgeId = (edge: Wire) => edge.source + ":" + edge.target
export const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), v => v.toString(16).padStart(2, "0")).join("")
export const errorMessage = (error: unknown) => error instanceof Error ? error.message : "操作未完成，请稍后再试"
export const money = (fen?: number | null) => fen == null ? "暂无法估价" : "¥" + (fen / 100).toFixed(2)
export const cardWidth = 304
export const cardHeight = 226

// Resolve per node: an imported project can use two versions of the same tool.
// Placeholders never enter the catalog or get an executable editor.
export function resolveTool(tools: Tools, node: Card): Tool {
  const tool = Object.hasOwn(tools, node.tool) ? tools[node.tool] : undefined
  if (tool && tool.version === node.tool_version) return tool
  const unavailable = "缺少工具 " + node.tool + " v" + node.tool_version
  return {
    id: node.tool, version: node.tool_version, label: "只读节点", description: unavailable,
    category: "", output: node.kind, inputs: {text: 0, image: 0, video: 0}, parameters: {},
    editor: "", transport: "server", executor: "missing", unavailable, readonly: true,
  }
}

export function makeCard(graph: Graph, tool: Tool, title?: string): Card {
  let count = graph.nodes.filter(n => n.tool === tool.id).length + 1
  while (graph.nodes.some(n => n.title === tool.label + " " + count)) count++
  return {
    id: id(), kind: tool.output, tool: tool.id, tool_version: tool.version,
    params: Object.fromEntries(Object.entries(tool.parameters).map(([key, spec]) => [key, spec.default])),
    title: title?.slice(0, 80).trim() || tool.label + " " + count, prompt: "", ratio: "16:9", duration: 5,
    asset_id: null, mode: "first_frame_only", video_choice: null, group: null,
  }
}

export function insert(frame: Frame, card: Card, point: Point, wires: Wire[] = []): Frame {
  const {document: doc, layout} = frame
  const pos = {...point}
  const occupied = Object.values(layout.positions)
  while (occupied.some(p => Math.abs(p.x - pos.x) < cardWidth + 20 && Math.abs(p.y - pos.y) < cardHeight + 32)) {
    pos.y += cardHeight + 60
  }
  return {
    document: {...doc, nodes: [...doc.nodes, card], edges: [...doc.edges, ...wires]},
    layout: {...layout, positions: {...layout.positions, [card.id]: pos}},
  }
}

export function checkWire(doc: Graph, tools: Tools, source: string, target: string) {
  const from = doc.nodes.find(n => n.id === source)
  const to = doc.nodes.find(n => n.id === target)
  if (!from || !to) return "请选择输入端"
  const tool = resolveTool(tools, to)
  if (tool.readonly) return "缺少对应工具，暂时无法修改其输入"
  const limit = tool.inputs[from.kind]
  if (!limit) return tool.label + "不支持" + labels[from.kind] + "输入"
  if (doc.edges.some(e => e.source === source && e.target === target)) return "这两个节点已连接"
  const same = new Set(doc.nodes.filter(n => n.kind === from.kind).map(n => n.id))
  if (doc.edges.filter(e => e.target === target && same.has(e.source)).length >= limit)
    return "该节点最多接收 " + limit + " 个" + labels[from.kind] + "输入"
  const children = new Map<string, string[]>()
  doc.edges.forEach(e => children.set(e.source, [...(children.get(e.source) || []), e.target]))
  const pending = [target], seen = new Set<string>()
  while (pending.length) {
    const current = pending.pop()!
    if (current === source) return "不能循环连线，请拉出一个新分支"
    if (seen.has(current)) continue
    seen.add(current)
    pending.push(...(children.get(current) || []))
  }
  return ""
}

export function connect(doc: Graph, tools: Tools, from: Card, to: Card): Graph {
  const issue = checkWire(doc, tools, from.id, to.id)
  if (issue) throw new Error(issue)
  const edges = [...doc.edges, { source: from.id, target: to.id, asset_id: from.asset_id }]
  const images = new Set(doc.nodes.filter(n => n.kind === "image").map(n => n.id))
  const count = edges.filter(e => e.target === to.id && images.has(e.source)).length
  const mode = count > 2 ? "reference_image" : count === 2 && to.mode === "first_frame_only" ? "first_last_frame" : to.mode
  const nodes = to.tool === "video" ? doc.nodes.map(n => n.id === to.id ? {...n, mode} : n) : doc.nodes
  return { ...doc, nodes, edges }
}

export function withAsset(doc: Graph, tools: Tools, nodeId: string, asset: Asset): Graph {
  const locked = new Set(doc.nodes.filter(n => resolveTool(tools,n).readonly).map(n=>n.id))
  if (locked.has(nodeId)) return doc
  return { ...doc,
    nodes: doc.nodes.map(n => n.id === nodeId ? { ...n, asset_id: asset.id } : n),
    // A pending input may bind once. Existing downstream references never follow a retake.
    edges: doc.edges.map(e => e.source === nodeId && !e.asset_id && !locked.has(e.target) ? {...e, asset_id: asset.id} : e),
  }
}

export function removeNodes(frame: Frame, ids: string[]): Frame {
  const {document: doc, layout} = frame
  const nodes = doc.nodes.filter(n => !ids.includes(n.id))
  const edges = doc.edges.filter(e => !ids.includes(e.source) && !ids.includes(e.target))
  const groups = Object.fromEntries(Object.entries(doc.groups).filter(([key]) => nodes.some(n => n.group === key)))
  const positions = Object.fromEntries(Object.entries(layout.positions).filter(([key]) => !ids.includes(key)))
  return { document: {...doc, nodes, edges, groups}, layout: {...layout, positions} }
}

export function arrange(frame: Frame): Frame {
  const {nodes, edges} = frame.document
  const columns = new Map<string, number>()
  const parents = new Map<string, string[]>()
  edges.forEach(e => parents.set(e.target, [...(parents.get(e.target) || []), e.source]))
  function depth(key: string): number {
    if (!columns.has(key)) columns.set(key, Math.max(0, ...(parents.get(key) || []).map(p => 1 + depth(p))))
    return columns.get(key)!
  }
  const lanes: string[][] = []
  for (const node of nodes) (lanes[depth(node.id)] ??= []).push(node.id)
  const positions: Record<string, Point> = {}
  lanes.forEach((lane, col) => lane.forEach((key, row) => {
    positions[key] = {x: 440 * col, y: 324 * (row - (lane.length - 1) / 2)}
  }))
  return {...frame, layout: {...frame.layout, positions}}
}

export const versionsOf = (card: Card, assets: Asset[]) => assets.filter(a =>
  (a.node_id === card.id && a.kind === card.kind) || a.id === card.asset_id)

export function downloadDraft(project: string, frame: Frame) {
  const file = new Blob([JSON.stringify({project, ...frame}, null, 2)], {type: "application/json"})
  const anchor = document.createElement("a")
  anchor.href = URL.createObjectURL(file)
  anchor.download = "映作画布-" + frame.document.title + ".json"
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(anchor.href), 3000)
}

export class SaveFailure extends Error {
  constructor(message: string, readonly conflict: boolean) { super(message) }
}

export async function writeFrame(project: string, value: Frame, rev: Revision, layoutOnly: boolean, keepalive: boolean) {
  const body = JSON.stringify({...rev, layout: value.layout, ...(!layoutOnly && {document: value.document})})
  const res = await fetch(apiBase + canvasPath(project) + (layoutOnly ? "/layout" : ""), {
    method: "PATCH", headers: {"Content-Type": "application/json"}, body,
    keepalive: keepalive && body.length < 18000,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok || typeof data?.revision !== "number") {
    throw new SaveFailure(typeof data?.detail === "string" ? data.detail :
      data?.detail?.[0]?.msg || "画布未能保存，请检查网络", res.status === 409)
  }
  return data as Revision
}

export function upload(project: string, node: string, file: File) {
  const body = new FormData()
  body.set("file", file)
  return call<Asset>(canvasPath(project) + "/media?node_id=" + node, body)
}
