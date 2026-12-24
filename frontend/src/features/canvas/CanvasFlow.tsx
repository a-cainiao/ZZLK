import { useMemo, useState, type ReactNode } from "react"
import {
  Background, MarkerType, Position, ReactFlow, SelectionMode, useReactFlow, useViewportStore,
  type Edge, type Viewport,
} from "@xyflow/react"
import { Hand, Maximize, Minus, MousePointer2, Plus, Waypoints } from "lucide-react"
import { nodeTypes, type FlowCard, type Action } from "./CanvasCard"
import { FoldedGroup, GroupFrames, foldedNode, moveCards, projectGroups, type FoldedCard } from "./CanvasGroups"
import {
  arrange, cardHeight, cardWidth, checkWire, edgeId, resolveTool, versionsOf,
  type Card, type Point, type Tools,
} from "./model"
import type { CanvasDocument } from "./useDocument"
import type { CanvasRuns } from "./useRuns"

export const fitOptions = {padding: .18, maxZoom: 1.08, minZoom:.1, duration:240}
const defaultViewport = {x:0,y:0,zoom:1}
// Controlled nodes are rebuilt on every edit. React Flow clears implicit
// handle bounds on replacement, even when a fixed-size card has not resized.
const centerY=(cardHeight+34)/2
const inputPort={type:"target" as const,position:Position.Left,x:-12,y:centerY-7,width:14,height:14}
const outputPort={type:"source" as const,position:Position.Right,x:cardWidth-4,y:centerY-11,width:22,height:22}

const flowTypes={...nodeTypes,folded:FoldedGroup}
type VisibleNode=FlowCard|FoldedCard
type VisibleWire={source:string;target:string;pending:boolean;lit:boolean;count:number}
const expandFirst="请先展开分组，再修改连线"

function Zoom({hand, toggle, count, tidy}: {hand:boolean;toggle:()=>void;count:number;tidy:()=>void}) {
  const api = useReactFlow()
  const zoom = useViewportStore(s=>Math.round(s.transform[2]*100))
  return <div className="fc-hud fc-float nopan nodrag">
    <button title={hand?"切换到选择":"切换到平移"} aria-pressed={hand} onClick={toggle}>{hand?<Hand/>:<MousePointer2/>}</button>
    <em/><button title="缩小" onClick={()=>void api.zoomOut({duration:180})}><Minus/></button>
    <button className="fc-percent" title="恢复 100%" onClick={()=>void api.zoomTo(1,{duration:200})}>{zoom}%</button>
    <button title="放大" onClick={()=>void api.zoomIn({duration:180})}><Plus/></button>
    <button title="适配画布" disabled={!count} onClick={()=>void api.fitView(fitOptions)}><Maximize/></button>
    <button title="整理布局" disabled={count<2} onClick={tidy}><Waypoints/></button>
  </div>
}

type Props = {
  project: string; tools: Tools; store: CanvasDocument; runs: CanvasRuns
  selected: string[]; select: (keys: string[])=>void
  edit: (key: string, patch: Partial<Card>, merge?: string)=>void
  act: (action: Action, key: string)=>void
  menu: (point: Point, from?: string)=>void; dismiss:()=>void
  connect: (from: Card,to: Card)=>void; notify:(text:string)=>void
  children: ReactNode; light: boolean
}

export function CanvasFlow({project,tools,store,runs,selected,select,edit,act,menu,dismiss,connect,notify,children,light}: Props) {
  const {frame,change,update,endDrag} = store
  const {document: doc, layout} = frame
  const api = useReactFlow<VisibleNode>()
  const [hand, setHand] = useState(false)
  const [dragging, setDragging] = useState(false)
  const {nodes,edges,folded,expanded,actions} = useMemo(()=>{
    const {expanded,folded,byMember}=projectGroups(frame)
    const actions={
      select:(ids:string[])=>{dismiss();select(ids)},
      toggle:(key:string)=>{
        dismiss()
        select([])
        change(f=>{
          const hidden=f.layout.collapsed_groups || []
          const collapsed_groups=hidden.includes(key) ? hidden.filter(id=>id!==key) : [...hidden,key]
          return {...f,layout:{...f.layout,collapsed_groups}}
        })
      },
    }
    const lookup = new Map(doc.nodes.map(n=>[n.id,n]))
    const index = new Map(runs.assets.map(a=>[a.id,a]))
    const posters = new Map<string,string>()
    const waiting = new Set<string>(), newer = new Set<string>()
    const wires = new Map<string,VisibleWire>()
    const outgoing = new Set<string>()
    for(const e of doc.edges) {
      const from = lookup.get(e.source)!
      outgoing.add(e.source)
      if (from.kind==="image" && e.asset_id && !posters.has(e.target)) posters.set(e.target,e.asset_id)
      const pending = from.kind==="text" ? !from.prompt.trim() : !e.asset_id
      if(pending) waiting.add(e.target)
      if(e.asset_id && from.asset_id && from.asset_id!==e.asset_id) newer.add(e.target)
      const src=byMember.get(e.source), dst=byMember.get(e.target)
      if(src && src===dst) continue
      if(src) src.outputs++
      if(dst) dst.inputs++
      const source=src?.id || e.source, target=dst?.id || e.target
      const id=edgeId({...e,source,target})
      const lit = selected.includes(e.target) || selected.includes(e.source)
      const wire=wires.get(id)
      if(wire) {wire.pending ||= pending;wire.lit ||= lit;wire.count++}
      else wires.set(id,{source,target,lit,pending,count:1})
    }
    const title=(id:string)=>folded.get(id)?.name || lookup.get(id)!.title
    const edges:Edge[]=Array.from(wires,([id,{source,target,lit,pending,count}])=>{
      const color = light ? (lit ? "#6a50d6" : "#938caa") : (lit ? "#af9aff" : "#817f9e")
      return {id,source,target,
        style:{stroke:color,strokeWidth:lit?2.1:1.7,strokeDasharray:pending?"6 5":undefined},
        markerEnd:{type:MarkerType.ArrowClosed,color,width:14,height:14}, interactionWidth:18,
        label:count>1 ? count+" 条" : undefined,
        labelStyle:{fill:"var(--text)"},labelBgStyle:{fill:"var(--tint)"},labelBgBorderRadius:6,
        ariaLabel:title(source)+" → "+title(target)+(count>1 ? "，共 "+count+" 条连线" : "")}
    })
    const nodes:VisibleNode[]=doc.nodes.filter(n=>!byMember.has(n.id)).map<FlowCard>(n=>{
      const asset = index.get(n.asset_id || "")
      const versions = versionsOf(n, runs.assets)
      const active = selected.includes(n.id)
      const tool=resolveTool(tools,n)
      const canBranch=Object.values(tools).some(t=>t.inputs[n.kind])
      const accepts=Object.keys(tool.inputs).length>0
      return {id:n.id,type:"creative",selected:active,position:layout.positions[n.id],width:cardWidth,height:cardHeight,
        measured:{width:cardWidth,height:cardHeight},
        handles:[...(accepts?[inputPort]:[]),...(canBranch||outgoing.has(n.id)?[outputPort]:[])],
        data:{item:n,project,tool,asset,poster:index.get((asset ? asset.inputs[0] : posters.get(n.id)) || ""),
          total:versions.length,version:versions.findIndex(a=>a.id===n.asset_id)+1,selectedAlone:active&&selected.length===1,
          run:runs.runs.find(r=>r.node_id===n.id),needsInput:waiting.has(n.id),newer:newer.has(n.id),
          canBranch,act,edit}}
    })
    for(const group of folded.values()) nodes.push(foldedNode(group,layout,selected,actions))
    return {nodes,edges,folded,expanded,actions}
  }, [project,frame,change,tools,selected,select,dismiss,runs.assets,runs.runs,act,edit,light])

  function remember(v: Viewport) {
    change(f=>{
      const old = f.layout.viewport || defaultViewport
      if (old.x===v.x && old.y===v.y && old.zoom===v.zoom) return f
      return {...f,layout:{...f.layout,viewport:v}}
    },"viewport")
  }

  function tidy() {
    change(arrange)
    requestAnimationFrame(()=>void api.fitView(fitOptions))
  }
  function stop() { endDrag(); setDragging(false) }
  const byId = (key:string) => doc.nodes.find(n=>n.id===key)!
  return <ReactFlow<VisibleNode> className="fc-flow" nodes={nodes} edges={edges} nodeTypes={flowTypes}
    minZoom={.1} maxZoom={2.5} defaultViewport={layout.viewport || defaultViewport}
    deleteKeyCode={null} nodesFocusable={false} edgesFocusable={false} elementsSelectable
    selectionMode={SelectionMode.Partial} selectionOnDrag={!hand} panOnDrag={hand ? [0,1] : [1]}
    zoomOnDoubleClick={false} multiSelectionKeyCode={["Meta","Control","Shift"]}
    connectOnClick={false} connectionRadius={30} connectionDragThreshold={4}
    onMoveEnd={(_,v)=>remember(v)} onPaneClick={()=>{select([]);dismiss()}}
    onDoubleClick={e=>{
      if ((e.target as Element).classList.contains("react-flow__pane")) menu({x:e.clientX,y:e.clientY})
    }}
    onPaneContextMenu={e=>{e.preventDefault();menu({x:e.clientX,y:e.clientY})}}
    onNodeDragStart={()=>{setDragging(true);dismiss()}} onNodeDragStop={stop}
    onSelectionDragStart={()=>setDragging(true)} onSelectionDragStop={stop}
    onNodesChange={changes=>{
      const moves=changes.getByType("position")
      if (moves.length) change(f=>moveCards(f,folded,moves),"drag")
      if(changes.getByType("select").length) select(changes.applyTo(nodes).filter(n=>n.selected)
        .flatMap(n=>folded.get(n.id)?.ids || [n.id]))
    }}
    onNodeClick={event=>{if(!(event.target as Element).closest("button,a,.fc-port"))dismiss()}}
    isValidConnection={c=>!checkWire(doc,tools,c.source,c.target)}
    onConnect={c=>connect(byId(c.source),byId(c.target))}
    onConnectEnd={(event,state)=>{
      if (!state.fromNode || state.isValid) return
      const from=state.fromNode.id
      if (state.toNode) {
        notify(folded.has(state.toNode.id) ? expandFirst : checkWire(doc,tools,from,state.toNode.id) || "请连接左侧输入端")
        return
      }
      const p = "changedTouches" in event ? event.changedTouches[0] : event
      if(!p) return
      const hit = document.elementFromPoint(p.clientX,p.clientY)
      const target = hit?.closest(".react-flow__node")?.getAttribute("data-id")
      if (target && folded.has(target)) notify(expandFirst)
      else if (target && target!==from) connect(byId(from),byId(target))
      else if(hit?.closest(".react-flow__pane")) menu({x:p.clientX,y:p.clientY},from)
    }}
    onEdgeClick={(_,edge)=>{
      if(folded.has(edge.source) || folded.has(edge.target)) return notify(expandFirst)
      if(resolveTool(tools,byId(edge.target)).readonly) return notify("缺少对应工具，暂时无法修改其输入")
      update(d=>({...d,edges:d.edges.filter(e=>edgeId(e)!==edge.id)}))
      notify("已断开输入，可撤销")
    }}
    connectionLineStyle={{stroke:"#a797ff",strokeWidth:2}}>
    <Background gap={24} size={1.28} color={light?"#cbccda":"#34343d"} bgColor={light?"#f2f3f8":"#131417"}/>
    <GroupFrames groups={expanded} positions={layout.positions} {...actions}/>
    <Zoom hand={hand} toggle={()=>setHand(!hand)} count={nodes.length} tidy={tidy}/>
    {!dragging && children}
  </ReactFlow>
}
