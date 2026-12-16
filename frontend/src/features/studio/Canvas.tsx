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
import type { ShotDesign, TextOrigin } from "./client"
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

type StepNode = Node<{ step: Step; index: number; status: string; focused: boolean; origin?: TextOrigin }, "step">
const sides = Object.values(Position)
function StepCard({ data: { step, index, status, focused, origin }, selected }: NodeProps<StepNode>) {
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
        title={step.description}
        aria-pressed={selected}
      >
        <StepIcon step={step} />
        <span className="studio-step-body">
          <strong>{step.label}</strong>
          <span>
            {step.summary ?? step.agent}
            <i />
            <StepStatus status={status} origin={origin} />
          </span>
        </span>
        <span className="studio-step-index">{String(index + 1).padStart(2, "0")}</span>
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

export function Canvas({ projectId, definition, selected, focus, status, origins, onPick, onSelect }: CanvasProps) {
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
    return {
      id: step.id,
      type: "step",
      width,
      height,
      measured: { width, height },
      position: positions[step.id] ?? { x: col * (width + 44), y: row * (height + 36) },
      selected: selected.includes(step.id),
      data: { step, index, status: status[step.id] ?? "idle", focused: focus === step.id, origin: origins[step.id] },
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
  designs?: ShotDesign[]
  selected: number[]
  onChange: (ids: number[]) => void
}

export function ShotStrip({ scenes, designs, selected, onChange }: ShotStripProps) {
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
            <span>
              {selected.length ? `已选 ${selected.length} / ${scenes.length} 镜` : `共 ${scenes.length} 镜`}
            </span>
            <span>
              {scenes
                .filter((s) => !selected.length || selected.includes(s.scene_index))
                .reduce((sum, s) => sum + s.duration, 0)}{" "}
              秒
            </span>
            {!!count && <span title="按当前设置计算，未扣除已有图片">参考帧 {count} 张</span>}
            <span className="studio-shots-hint">
              <SquareDashedMousePointer size={13} />
              点击多选
            </span>
          </>
        )}
      </header>
      {scenes.length === 0 ? (
        <p>
          <FileText size={15} />
          完成分镜设计后，可在这里选择要调试的镜头。
        </p>
      ) : (
        <div className="studio-shot-list">
          <button type="button" aria-pressed={!selected.length} onClick={() => onChange([])}>
            全部
          </button>
          {scenes.map(({ scene_index: id, title, description, duration }) => {
            const checked = selected.includes(id)
            const design = designs?.find((row) => row.scene_index === id)
            return (
              <button
                type="button"
                key={id}
                aria-pressed={checked}
                title={description}
                onClick={() =>
                  onChange(checked ? selected.filter((n) => n !== id) : [...selected, id].sort((a, b) => a - b))
                }
              >
                <span>
                  {String(id).padStart(2, "0")}
                  {checked && <Check size={12} />}
                </span>
                <strong>{title || description || "镜头 " + id}</strong>
                <small>{duration}s{design && (design.count === 2 ? " · 首尾帧" : " · 仅首帧")}</small>
              </button>
            )
          })}
        </div>
      )}
    </section>
  )
}
