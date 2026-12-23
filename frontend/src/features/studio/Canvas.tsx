import { useEffect, useRef, useState } from "react"
import {
  Background,
  Handle,
  MarkerType,
  Panel,
  Position,
  ReactFlow,
  SelectionMode,
  useReactFlow,
  useViewportStore,
  type Edge,
  type Node,
  type NodeProps,
  type XYPosition,
} from "@xyflow/react"
import {
  AudioLines,
  Captions,
  Check,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleX,
  Clapperboard,
  FileText,
  Film,
  FolderArchive,
  Image,
  Layers3,
  Lightbulb,
  Link2,
  ListTree,
  LoaderCircle,
  LockKeyhole,
  Maximize,
  Minus,
  Plus,
  RefreshCw,
  RotateCcw,
  ScanEye,
  Shapes,
  SquareDashedMousePointer,
  SquarePen,
  Video,
  Workflow,
  type LucideIcon,
} from "lucide-react"
import "@xyflow/react/dist/style.css"
import type { Project, TextOrigin } from "./client"
import "./canvas.css"

export type Step = {
  summary?: string
  id: string
  label: string
  deps: string[]
  agent: string
  description: string
  scope: "project" | "scene"
  kind: string
}

type CanvasProps = {
  projectId: string
  project: Project
  definition: Step[]
  selected: string[]
  focus: string
  status: Record<string, string>
  origins: Record<string, TextOrigin>
  onPick: (id: string, multi: boolean) => void
  onSelect: (ids: string[]) => void
}

// Only the presentation is local. Connections and run order come from the server.
const layout: Record<string, [number, number, LucideIcon]> = {
  brief: [0, 0, Lightbulb],
  outline_gen: [1, 0, ListTree],
  story_gen: [2, 0, SquarePen],
  key_elements: [0, 1, Shapes],
  storyboard: [1, 1, Clapperboard],
  asset_binding: [2, 1, Link2],
  generate_ref_images: [2, 2, Image],
  video_generation: [2, 3, Video],
  quality_check: [1, 3, ScanEye],
  voiceover: [1, 2, AudioLines],
  subtitles: [0, 2, Captions],
  timeline: [0, 3, Layers3],
  video_integration: [0, 4, Film],
  asset_management: [1, 4, FolderArchive],
}
const states: Record<string, [string, LucideIcon]> = {
  idle: ["未运行", CircleDashed],
  success: ["已完成", CircleCheck],
  local: ["本地样稿", FileText],
  manual: ["手动编辑", SquarePen],
  mixed: ["混合来源", Layers3],
  running: ["运行中", LoaderCircle],
  stale: ["待更新", RefreshCw],
  partial: ["部分完成", CircleDot],
  failed: ["失败", CircleX],
}

export function StepIcon({ step }: { step: Step }) {
  const Icon = layout[step.id]?.[2] ?? Workflow
  return (
    <span className="studio-step-icon" data-kind={step.kind}>
      <Icon size={19} aria-hidden />
    </span>
  )
}

export function StepStatus({ status = "idle", origin }: { status?: string; origin?: TextOrigin }) {
  const display = status === "success" && origin && origin !== "model" ? origin : status
  const [label, Icon] = states[display] ?? states.idle
  return (
    <span className="studio-step-state" data-state={display}>
      <Icon size={12} aria-hidden />
      {label}
    </span>
  )
}

type StepNode = Node<{ step: Step; index: number; status: string; focused: boolean; origin?: TextOrigin
  locked: number[]; hint: string; waiting: boolean }, "step">
const sides = Object.values(Position)
function StepCard({ data: { step, index, status, focused, origin, locked, hint, waiting }, selected }: NodeProps<StepNode>) {
  return (
    <>
      {sides.map((side) => (
        <Handle key={side} position={side} type="source" id={side} isConnectable={false} />
      ))}
      {sides.map((side) => (
        <Handle key={side} position={side} type="target" id={side} isConnectable={false} />
      ))}
      <button
        type="button"
        className="studio-step"
        data-focus={focused}
        data-state={status}
        title={[step.description, hint, locked.length ? "锁定第 " + locked.join("、") + " 镜" : ""].filter(Boolean).join("\n")}
        aria-pressed={selected}
      >
        <StepIcon step={step} />
        <span className="studio-step-body">
          <strong>{step.label}</strong>
          <span>
            {hint ? <em className="studio-step-plan" data-waiting={waiting}>{hint}</em> : step.summary ?? step.agent}
            <i />
            <StepStatus status={status} origin={origin} />
          </span>
        </span>
        <span className="studio-step-index">
          {!!locked.length && <LockKeyhole size={10} aria-label={"已锁定 " + locked.length + " 镜"} />}
          {String(index + 1).padStart(2, "0")}
        </span>
      </button>
    </>
  )
}

const nodeTypes = { step: StepCard }
const fitOptions = { padding: "5%" as const, maxZoom: 1.18 }
const width = 178
const height = 66

function makeEdges(nodes: StepNode[]): Edge[] {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  return nodes.flatMap((to) =>
    to.data.step.deps.flatMap((id) => {
      const from = byId.get(id)
      if (!from) return []
      const dx = to.position.x - from.position.x
      const dy = to.position.y - from.position.y
      // Wrap between rows in the gutter, keeping the first six steps in reading order.
      const wrapsRow = dy > height && dy < 2 * height && dx < -2 * width
      const [sourceHandle, targetHandle] =
        !wrapsRow && Math.abs(dx / width) > Math.abs(dy / height)
          ? dx > 0
            ? [Position.Right, Position.Left]
            : [Position.Left, Position.Right]
          : dy > 0
            ? [Position.Bottom, Position.Top]
            : [Position.Top, Position.Bottom]
      const running = to.data.status === "running"
      const color =
        running || (from.selected && to.selected)
          ? "#645cf1"
          : from.data.status === "success"
            ? "#44ac92"
            : "#9ba8bf"
      return [
        {
          id: id + "-" + to.id,
          source: id,
          target: to.id,
          sourceHandle,
          targetHandle,
          type: "smoothstep",
          pathOptions: { offset: 10, borderRadius: 8 },
          selectable: false,
          animated: running,
          style: { stroke: color, strokeWidth: 1.8 },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 15, height: 15 },
        },
      ]
    })
  )
}

export function CanvasTools({ count, reset }: { count: number; reset: () => void }) {
  const { fitView, zoomIn, zoomOut } = useReactFlow()
  const w = useViewportStore((state) => state.width)
  const h = useViewportStore((state) => state.height)
  const zoom = useViewportStore((state) => Math.round(state.transform[2] * 100))
  const refit = useRef(fitView)
  useEffect(() => {
    refit.current = fitView
  }, [fitView])
  useEffect(() => {
    if (!w || !h || !count) return
    const frame = requestAnimationFrame(() => void refit.current(fitOptions))
    return () => cancelAnimationFrame(frame)
  }, [w, h, count])

  return (
    <Panel className="studio-canvas-tools" position="bottom-right">
      <button type="button" aria-label="缩小" title="缩小" onClick={() => void zoomOut()}>
        <Minus />
      </button>
      <span>{zoom}%</span>
      <button type="button" aria-label="放大" title="放大" onClick={() => void zoomIn()}>
        <Plus />
      </button>
      <button type="button" aria-label="适应画布" title="适应画布" onClick={() => void fitView(fitOptions)}>
        <Maximize />
      </button>
      <button
        type="button"
        aria-label="重置布局"
        title="重置布局"
        onClick={() => {
          reset()
          requestAnimationFrame(() => void fitView(fitOptions))
        }}
      >
        <RotateCcw />
      </button>
    </Panel>
  )
}

export function Canvas({ projectId, project, definition, selected, focus, status, origins, onPick, onSelect }: CanvasProps) {
  const storageKey = "studio.layout." + projectId
  const [positions, setPositions] = useState<Record<string, XYPosition>>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || "{}")
      return Object.fromEntries(
        definition.flatMap(({ id }) =>
          Number.isFinite(saved[id]?.x) && Number.isFinite(saved[id]?.y) ? [[id, saved[id]]] : []
        )
      )
    } catch {
      return {}
    }
  })
  useEffect(() => {
    const task = window.setTimeout(() => localStorage.setItem(storageKey, JSON.stringify(positions)), 180)
    return () => window.clearTimeout(task)
  }, [storageKey, positions])
  const boxing = useRef(false)
  let extra = 0
  const nodes: StepNode[] = definition.map((step, index) => {
    const [col, row] = layout[step.id] ?? [extra % 3, 5 + Math.floor(extra++ / 3)]
    const task = project.director_task
    const pending = project.run?.pending.includes(step.id)
    const waiting = !!(pending && task?.deferred[step.id]?.length && task.status === "waiting_input")
    const reused = task?.reused[step.id]?.length
    const hint = status[step.id] === "running" ? "" : waiting ? "待补齐" : pending ? "待执行" :
      reused && task?.status !== "stale" && !task?.scopes[step.id]?.length ? "已复用" : ""
    return {
      id: step.id,
      type: "step",
      width,
      height,
      measured: { width, height },
      position: positions[step.id] ?? { x: col * (width + 44), y: row * (height + 36) },
      selected: selected.includes(step.id),
      data: { step, index, status: status[step.id] ?? "idle", focused: focus === step.id, origin: origins[step.id],
        locked: project.locks[step.id] || [], hint, waiting },
    }
  })
  return (
    <div className="studio-canvas">
      <ReactFlow<StepNode>
        nodes={nodes}
        edges={makeEdges(nodes)}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={fitOptions}
        minZoom={0.25}
        maxZoom={2.2}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        deleteKeyCode={null}
        selectNodesOnDrag={false}
        zoomOnDoubleClick={false}
        panOnDrag={[1, 2]}
        selectionOnDrag
        selectionMode={SelectionMode.Partial}
        onNodeClick={(event, node) => onPick(node.id, event.ctrlKey || event.metaKey)}
        onPaneClick={() => onSelect([])}
        onSelectionStart={() => {
          boxing.current = true
        }}
        onSelectionEnd={() => {
          boxing.current = false
        }}
        onNodesChange={(changes) => {
          const moves = changes.getByType("position")
          if (moves.length)
            setPositions((previous) => {
              const next = { ...previous }
              for (const move of moves) if (move.position) next[move.id] = move.position
              return next
            })
          if (boxing.current && changes.getByType("select").length) {
            onSelect(
              changes
                .applyTo(nodes)
                .filter((node) => node.selected)
                .map((node) => node.id)
            )
          }
        }}
      >
        <Background gap={18} size={1.8} color="#d6dce9" bgColor="#f7f9fd" />
        <CanvasTools count={nodes.length} reset={() => setPositions({})} />
      </ReactFlow>
    </div>
  )
}

type ShotStripProps = {
  scenes: Array<{ scene_index: number; title: string; duration: number; description: string }>
  project: Project
  selected: number[]
  onChange: (ids: number[]) => void
}

const filters = {
  all: "全部分镜", missing: "缺原片", candidate: "有候选", review: "待审片", rejected: "已退回",
  failed: "文件异常", receipt: "待核对费用", locked: "已锁定", delivery: "剪辑用镜",
}
type Filter = keyof typeof filters

function shotFlags(p: Project, i: number) {
  const { outputs, valid, review } = p
  const clip = outputs.video_generation?.find(r => r.scene_index === i && valid.video_generation?.includes(i))
  const available = review.local_clips.includes(i)
  const changed = review.outdated_reviews?.includes(i)
  const pending = review.pending_receipts?.includes(i)
  const cut = p.edit_decision?.cuts.some(r => r.scene_index === i) ?? true
  const failed = review.unavailable_clips?.includes(i) || (valid.quality_check?.includes(i) &&
    outputs.quality_check?.some(r => r.scene_index === i && r.file_status === "failed"))
  const returned = [clip,
    outputs.generate_ref_images?.find(r => r.scene_index === i && valid.generate_ref_images?.includes(i)),
    outputs.voiceover?.find(r => r.scene_index === i && valid.voiceover?.includes(i)),
  ].some(row => row?.review?.verdict === "rejected")
  const flags = {
    all: true, missing: !available, candidate: !!review.clip_matches?.[i]?.length,
    review: available && (!clip?.review || !!changed) && !failed, rejected: returned, failed: failed || review.missing_speech?.includes(i),
    receipt: pending, locked: Object.values(p.locks).some(ids => ids.includes(i)), delivery: cut,
  }
  const label = pending ? "待核对费用" : flags.failed ? "文件异常" : returned ? "已退回" :
    !cut ? "未入剪辑" : changed ? "待重审" : available ? clip?.review?.verdict === "approved" ? "审片通过" : "待审片" :
    flags.candidate ? "有候选" : p.director_task?.deliverable === "mp4" ? "缺原片" : ""
  return { flags, label }
}

export function ShotStrip({ scenes, project, selected, onChange }: ShotStripProps) {
  const [filter, show] = useState<Filter>("all")
  const designs = project.shot_design
  const rows = scenes.map(shot => ({...shot, ...shotFlags(project, shot.scene_index)}))
  const visible = rows.filter(row => row.flags[filter])
  const filtered = filter !== "all"
  const hidden = selected.filter(i => !visible.some(row => row.scene_index === i))
  const count = designs?.reduce((sum, d) => sum + (!selected.length || selected.includes(d.scene_index) ? d.count : 0), 0)
  return (
    <section className="studio-shots" aria-label="分镜范围">
      <header>
        <strong>
          <Clapperboard size={15} />
          分镜
        </strong>
        {scenes.length > 0 && (
          <>
            <span aria-live="polite">
              {selected.length ? `已选 ${selected.length} / ${scenes.length} 镜` : `范围 · 全部 ${scenes.length} 镜`}
              {!!hidden.length && <b className="studio-hidden-shots">含 {hidden.length} 镜未显示</b>}
            </span>
            <span className="studio-shot-duration">
              {scenes
                .filter((s) => !selected.length || selected.includes(s.scene_index))
                .reduce((sum, s) => sum + s.duration, 0)}{" "}
              秒
            </span>
            {!!count && <span className="studio-shot-frames" title="按当前设置计算，未扣除已有图片">参考帧 {count} 张</span>}
            <span className="studio-shots-hint">
              <SquareDashedMousePointer size={13} />
              点击多选
            </span>
            <select aria-label="筛选分镜" value={filter} title="仅筛选显示，点击下方按钮可替换调试范围"
              onChange={e => show(e.target.value as Filter)}>
              {(Object.keys(filters) as Filter[]).map(key => {
                const n = rows.filter(row => row.flags[key]).length
                return <option key={key} value={key} disabled={!n && key !== filter}>{filters[key]} · {n}</option>
              })}
            </select>
          </>
        )}
      </header>
      {scenes.length === 0 ? (
        <p>
          <FileText size={15} />
          完成分镜设计后，可在这里选择要调试的镜头。
        </p>
      ) : (
        <div className="studio-shot-list" key={filter}>
          {filtered ? <button type="button" className="studio-select-filtered" disabled={!visible.length}
            title="用当前筛选结果替换调试范围，并显示所有分镜"
            onClick={() => { if (visible.length) { onChange(visible.map(row => row.scene_index)); show("all") } }}>
            仅选这 {visible.length} 镜
          </button> : <button type="button" aria-pressed={!selected.length} onClick={() => onChange([])}>
            全部
          </button>}
          {!visible.length && <span>没有符合条件的镜头，调试范围未改变。</span>}
          {visible.map(({ scene_index: id, title, description, duration, flags, label }) => {
            const checked = selected.includes(id)
            const design = designs?.find((row) => row.scene_index === id)
            return (
              <button
                type="button"
                key={id}
                aria-pressed={checked}
                title={[description, label, flags.locked ? "有锁定结果" : ""].filter(Boolean).join("\n")}
                onClick={() =>
                  onChange(checked ? selected.filter((n) => n !== id) : [...selected, id].sort((a, b) => a - b))
                }
              >
                <span>
                  {String(id).padStart(2, "0")}
                  {checked && <Check size={12} />}
                  {flags.locked && <LockKeyhole size={10} aria-label="有锁定结果" />}
                </span>
                <strong>{title || description || "镜头 " + id}</strong>
                <small data-warning={!!(flags.receipt || flags.failed || flags.rejected)}>{duration}s
                  {label ? " · " + label : design && (design.count === 2 ? " · 首尾帧" : " · 仅首帧")}</small>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
