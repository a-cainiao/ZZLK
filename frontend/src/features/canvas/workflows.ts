import {cardWidth, cardHeight, connect, id, makeCard, type Frame, type Point, type Tools, type WorkflowTemplate} from "./model"
import {cameraMoves} from "./proposals"

export function capture(frame:Frame, ids:string[], title:string):WorkflowTemplate {
  const doc=frame.document
  const picked=new Set(ids)
  const nodes=doc.nodes.filter(n=>picked.has(n.id)).map(n=>({...n,asset_id:null}))
  const groups=Object.fromEntries(Object.entries(doc.groups).filter(([k])=>nodes.some(n=>n.group===k)))
  const edges=doc.edges.filter(e=>picked.has(e.source)&&picked.has(e.target)).map(e=>({...e,asset_id:null}))
  const positions=Object.fromEntries(nodes.map(n=>[n.id,frame.layout.positions[n.id]]))
  return {id:id(),title,nodes,groups,edges,positions}
}

export function builtin(frame:Frame,tools:Tools,kind:"pair"|"story"):WorkflowTemplate {
  const pair=kind==="pair",doc=frame.document
  const a=makeCard(doc,pair?tools.image:tools.text,pair?"参考图":"创意")
  const [still,push]=cameraMoves
  const b=makeCard(doc,pair?tools.video:tools.image,pair?still.title:"画面")
  const c=makeCard(doc,tools.video,pair?push.title:"镜头")
  b.prompt=pair?still.prompt:""
  c.prompt=push.prompt
  const graph={...doc,nodes:[a,b,c],edges:[]}
  const first=connect(graph,tools,a,b)
  const {nodes,edges}=connect(first,tools,pair?a:b,c)
  return {id:id(),title:pair?"一图两种运镜":"从文字到视频",nodes,edges,groups:{},positions:{
    [a.id]:{x:0,y:0},[b.id]:{x:440,y:pair?-164:0},[c.id]:{x:pair?440:880,y:pair?164:0},
  }}
}

// A template has its own namespace. Preserve its relative layout, moving the
// whole group clear of existing work instead of displacing individual nodes.
export function instantiate(frame:Frame,t:WorkflowTemplate,center:Point) {
  const doc=frame.document
  if(doc.nodes.length+t.nodes.length>500 || doc.edges.length+t.edges.length>3000)
    throw new Error("剩余画布空间不足，请移出部分节点或连线")
  if(Object.keys(doc.groups).length+Object.keys(t.groups).length>250)
    throw new Error("画布最多可有 250 个分组")
  const ids=new Map(t.nodes.map(n=>[n.id,id()]))
  const groupIds=new Map(Object.keys(t.groups).map(k=>[k,id()]))
  const groups={...doc.groups,...Object.fromEntries(Object.entries(t.groups).map(([k,name])=>[groupIds.get(k)!,name]))}
  const nodes=t.nodes.map(n=>({...n,id:ids.get(n.id)!,asset_id:null,group:n.group?groupIds.get(n.group)!:null}))
  const edges=t.edges.map(e=>({source:ids.get(e.source)!,target:ids.get(e.target)!,asset_id:null}))
  const points=Object.values(t.positions)
  const xs=points.map(p=>p.x),ys=points.map(p=>p.y)
  const left=Math.min(...xs),top=Math.min(...ys)
  const w=Math.max(...xs)-left+cardWidth,h=Math.max(...ys)-top+cardHeight
  const x=center.x-w/2
  let y=center.y-h/2
  const nearby=Object.values(frame.layout.positions).filter(p=>p.x+cardWidth+50>x&&p.x<x+w+50)
  for(const p of nearby.sort((a,b)=>a.y-b.y)){
    if(p.y+cardHeight+72>y&&p.y<y+h+72) y=p.y+cardHeight+72
  }
  const positions={...frame.layout.positions}
  for (const [k,p] of Object.entries(t.positions)) positions[ids.get(k)!]={x:p.x-left+x,y:p.y-top+y}
  const next:Frame={
    document:{...doc,groups,nodes:[...doc.nodes,...nodes],edges:[...doc.edges,...edges]},
    layout:{...frame.layout,positions},
  }
  return {next,nodes}
}
