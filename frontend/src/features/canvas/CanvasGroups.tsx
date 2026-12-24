import { Handle, Position, ViewportPortal, type Node, type NodeProps } from "@xyflow/react"
import { ChevronDown, ChevronRight, Group, Layers } from "lucide-react"
import { cardHeight, cardWidth, type Frame, type Layout, type Point } from "./model"
import "./groups.css"

type Cluster = { key:string; name:string; ids:string[] }
type Fold = Cluster & { id:string; anchor:string; inputs:number; outputs:number }
type GroupActions = { select:(ids:string[])=>void; toggle:(key:string)=>void }
export type FoldedCard = Node<Fold & GroupActions, "folded">

const width=272, height=86
const offset={x:(cardWidth-width)/2,y:(cardHeight+34-height)/2}
const ports=[
  {type:"target" as const,position:Position.Left,x:-5,y:height/2-5,width:10,height:10},
  {type:"source" as const,position:Position.Right,x:width-5,y:height/2-5,width:10,height:10},
]

// A fold is a view over the real nodes. Its synthetic id can never be a
// document id. No derived position, edge or generated asset is persisted.
export function projectGroups({document:doc,layout}: Frame) {
  const members=new Map<string,string[]>()
  for(const n of doc.nodes) if(n.group) {
    if(!members.has(n.group)) members.set(n.group,[])
    members.get(n.group)!.push(n.id)
  }
  const hidden=new Set(layout.collapsed_groups)
  const expanded:Cluster[]=[]
  const folded=new Map<string,Fold>()
  const byMember=new Map<string,Fold>()
  for(const [key,ids] of members) {
    const name=doc.groups[key]
    if(!hidden.has(key)) { expanded.push({key,ids,name});continue }
    // Anchor inside an existing card, including when an unrelated node
    // occupies the top-left corner of a sparse group's bounding box.
    const anchor=ids.reduce((a,b)=>{
      const p=layout.positions[a],q=layout.positions[b]
      return p.x<q.x || (p.x===q.x && p.y<=q.y) ? a : b
    })
    const group={key,name,ids,id:"group-"+key,anchor,inputs:0,outputs:0}
    folded.set(group.id,group)
    ids.forEach(id=>byMember.set(id,group))
  }
  return {expanded,folded,byMember}
}

function foldedPosition(positions:Layout["positions"],group:Fold) {
  const p=positions[group.anchor]
  return {x:p.x+offset.x,y:p.y+offset.y}
}

export function foldedNode(group:Fold, layout:Layout, selected:string[], actions:GroupActions):FoldedCard {
  return {
    id:group.id, type:"folded", selected:group.ids.every(id=>selected.includes(id)),
    position:foldedPosition(layout.positions,group), width,height,measured:{width,height},
    focusable:true, ariaLabel:"折叠分组 "+group.name, connectable:false, handles:ports,
    data:{...group,...actions},
  }
}

export function moveCards(frame:Frame,folded:Map<string,Fold>,moves:readonly {id:string;position?:Point}[]) {
  const positions={...frame.layout.positions}
  let changed=false
  for(const m of moves) {
    if(!m.position) continue
    const group=folded.get(m.id)
    const old=group ? foldedPosition(positions,group) : positions[m.id]
    if(!old || (old.x===m.position.x && old.y===m.position.y)) continue
    if(group) {
      const dx=m.position.x-old.x,dy=m.position.y-old.y
      for(const id of group.ids) positions[id]={x:positions[id].x+dx,y:positions[id].y+dy}
    } else positions[m.id]={x:m.position.x,y:m.position.y}
    changed=true
  }
  return changed ? {...frame,layout:{...frame.layout,positions}} : frame
}

export function FoldedGroup({data}:NodeProps<FoldedCard>) {
  const {key,name,ids,inputs,outputs,toggle,select}=data
  return <div className="fc-folded" onContextMenu={e=>{e.preventDefault();e.stopPropagation();select(ids)}}
    onDoubleClick={e=>{e.stopPropagation();toggle(key)}}>
    <Handle type="target" position={Position.Left} isConnectable={false} isConnectableStart={false}
      isConnectableEnd={false} style={{visibility:inputs?"visible":"hidden"}}/>
    <div className="fc-folded-icon"><Layers size={20}/></div>
    <div className="fc-folded-info"><strong title={name}>{name}</strong>
      <small>{ids.length} 个节点 · {inputs} 入 / {outputs} 出</small>
    </div>
    <button className="nodrag nopan" title="展开分组" aria-label={"展开分组 "+name} aria-expanded={false}
      onKeyDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();toggle(key)}}>展开<ChevronRight size={14}/></button>
    <Handle type="source" position={Position.Right} isConnectable={false} isConnectableStart={false}
      isConnectableEnd={false} style={{visibility:outputs?"visible":"hidden"}}/>
  </div>
}

export function GroupFrames({groups,positions,select,toggle}:GroupActions & {
  groups:Cluster[];positions:Layout["positions"]
}) {
  return <ViewportPortal>
    {groups.map(({key,name,ids})=>{
      const xs=ids.map(k=>positions[k].x), ys=ids.map(k=>positions[k].y)
      const x=Math.min(...xs), y=Math.min(...ys)
      return <div className="fc-group" key={key} style={{left:x-30,top:y-56,
        width:Math.max(...xs)-x+cardWidth+60,height:Math.max(...ys)-y+cardHeight+94}}>
        <div className="fc-group-caption nodrag nopan" onContextMenu={e=>{e.preventDefault();e.stopPropagation();select(ids)}}>
          <button title="选择整组" onClick={()=>select(ids)}><Group/><span>{name}</span></button>
          <button title="折叠分组" aria-label={"折叠分组 "+name} aria-expanded
            onClick={()=>toggle(key)}><ChevronDown size={16}/></button>
        </div>
      </div>
    })}
  </ViewportPortal>
}
