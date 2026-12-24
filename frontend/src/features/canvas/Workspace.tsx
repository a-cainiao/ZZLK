import { useCallback, useEffect, useRef, useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { useReactFlow } from "@xyflow/react"
import { useNavigate } from "react-router-dom"
import { LoaderCircle, Upload, X } from "lucide-react"
import { call, type Catalog } from "../studio/client"
import { CanvasFlow, fitOptions } from "./CanvasFlow"
import { Chrome, MultiSelect, Starter } from "./CanvasChrome"
import { FileDialog, GroupDialog, Help, MediaDialog, MissingToolDialog, PreviewDialog, RemoveDialog } from "./CanvasDialogs"
import { ProposalDialog } from "./ProposalDialog"
import { Assets, ConnectionList, Drawer, Popover, Projects, Tasks, Templates, ToolDirectory, ToolList, type Panel } from "./CanvasPanels"
import { CardEditor } from "./CardEditor"
import { canCut, CutTray } from "./CutTray"
import {
  cardWidth, cardHeight, connect, errorMessage, id, insert, makeCard, removeNodes, resolveTool, withAsset,
  type Asset, type Card, type Point, type Snapshot, type Tool, type Tools, type WorkflowTemplate,
} from "./model"
import { useDocument } from "./useDocument"
import { useRuns } from "./useRuns"
import { useFiles } from "./useFiles"
import { builtin, capture, instantiate } from "./workflows"
import type { Action, FlowCard } from "./CanvasCard"

type Props = {initial:Snapshot; tools:Tools; catalog:Catalog}
type Popup = {at:Point; position:Point; source?:string}
const titles: Record<Panel,string> = {
  projects:"我的项目",tools:"全部功能",quick:"添加节点",templates:"工作流模板",assets:"素材历史",versions:"历史版本",tasks:"画布任务",inputs:"连接节点",
}

export function Workspace({initial,tools,catalog}:Props) {
  const {project} = initial
  const store=useDocument(initial)
  const {frame,live,update,change,moveHistory}=store
  const {document:doc,layout}=frame
  const api=useReactFlow<FlowCard>()
  const navigate=useNavigate()
  const cache=useQueryClient()
  const [selection,select]=useState<string[]>([])
  const selected=doc.nodes.filter(n=>selection.includes(n.id))
  const hidden=(node:Card)=>!!node.group && layout.collapsed_groups?.includes(node.group)
  const single=selected.length===1 && !hidden(selected[0]) ? selected[0] : undefined
  const singleTool=single && resolveTool(tools,single)
  const readonly=selected.some(n=>resolveTool(tools,n).readonly)
  const [proposal,setProposal]=useState<Card[]>()
  const [details,setDetails]=useState<Card>()
  const [light,setLight]=useState(localStorage.getItem("canvas.theme")==="light")
  const [panel,setPanel]=useState<Panel>()
  const [outgoing,setOutgoing]=useState(false)
  const [popup,setPopup]=useState<Popup>()
  const [removing,setRemoving]=useState<string[]>([])
  const [naming,setNaming]=useState<"group"|"template">()
  const [help,setHelp]=useState(false)
  const [display,setDisplay]=useState<Asset[]>([])
  const [filing,file]=useState<Asset>()
  const [entering,setEntering]=useState(false)
  const [creating,setCreating]=useState(false)
  const [tray,setTray]=useState<string>()
  const [toast,setToast]=useState("")
  const timer=useRef<number | undefined>(undefined)
  const notify=useCallback((message:string)=>{
    setToast(message)
    window.clearTimeout(timer.current)
    timer.current=window.setTimeout(()=>setToast(""),4500)
  },[])
  const runs=useRuns(initial,store,tools,notify)
  const assets=new Map(runs.assets.map(a=>[a.id,a]))
  const source=doc.nodes.find(n=>n.id===popup?.source)
  const center=()=>api.screenToFlowPosition({x:window.innerWidth/2,y:window.innerHeight*.43})
  const origin=()=>{
    const {x,y}=center()
    return {x:x-cardWidth/2,y:y-cardHeight/2}
  }
  function dismiss() { setPopup(undefined);setPanel(undefined) }
  function show(next?:Panel) {setPopup(undefined);setPanel(next)}
  function toggle(next:Panel) {show(next===panel?undefined:next)}
  function guard(work:()=>void) {
    try {work()} catch(e){notify(errorMessage(e))}
  }
  async function go(path:string) {
    try {
      await store.flush()
      if(path.startsWith("/studio")) {
        localStorage.setItem("studio.active",project)
        cache.removeQueries({queryKey:["studio"],exact:true})
        cache.removeQueries({queryKey:["studio-project",project]})
      }
      navigate(path)
    } catch(e){notify(errorMessage(e))}
  }
  function open(key:string) {
    if(key===project) dismiss()
    else void go("/canvas/"+key)
  }
  async function create() {
    if(creating) return
    setCreating(true)
    try {
      await store.flush()
      const next=await call<{id:string}>("/canvases",{})
      open(next.id)
    } catch(e){notify(errorMessage(e))}
    finally{setCreating(false)}
  }
  function focus(key:string,force=false) {
    const group=live.current.document.nodes.find(n=>n.id===key)?.group
    if (group && live.current.layout.collapsed_groups?.includes(group)) {
      change(f=>({...f,layout:{...f.layout,collapsed_groups:f.layout.collapsed_groups?.filter(k=>k!==group)}}))
    }
    const p=live.current.layout.positions[key]
    if (!p) {notify("节点已移出画布，可在素材历史中查看结果");return}
    const middle={x:p.x+cardWidth/2,y:p.y+cardHeight/2}
    const screen=api.flowToScreenPosition(middle)
    const z=api.getZoom()
    if(force || screen.x<88+cardWidth*z/2 || screen.x>window.innerWidth-48-cardWidth*z/2 ||
       screen.y<92+cardHeight*z/2 || screen.y>window.innerHeight-70-cardHeight*z/2){
      const zoom=Math.min(window.innerWidth/395,force?1:z,1)
      void api.setCenter(middle.x,middle.y+Math.min(90,window.innerHeight*.11)/zoom,{zoom,duration:200})
    }
  }
  function placed(key:string) { dismiss(); select([key]); focus(key) }
  const files=useFiles({project,store,runs,tools,center:origin,placed,notify,open})
  const choose=()=>{dismiss();files.choose()}
  function locate(key:string) {dismiss();select([key]);focus(key,true)}

  function menu(at:Point,from?:string) {
    setPanel(undefined)
    select(from?[from]:[])
    const point=api.screenToFlowPosition(at)
    setPopup({at,position:{x:point.x-(from?0:cardWidth/2),y:point.y-cardHeight/2},source:from})
  }
  function add(tool:Tool, text="", at?:Point) {
    guard(()=>{
      const card=makeCard(live.current.document,tool)
      card.prompt=text.slice(0,6000)
      const pos=at || popup?.position || origin()
      change(f=>{
        const next=insert(f,card,pos)
        return source ? {...next,document:connect(next.document,tools,source,card)} : next
      })
      placed(card.id)
    })
  }
  function link(from:Card,to:Card) {
    guard(()=>{
      update(d=>connect(d,tools,from,to))
      placed(to.id)
    })
  }
  function duplicate(key:string) {
    const current=live.current.document
    const n=current.nodes.find(c=>c.id===key)
    if(!n) return
    if(resolveTool(tools,n).readonly) throw new Error("缺少对应工具，可将历史版本放入画布继续创作")
    const p=live.current.layout.positions[key]
    const card={...n,id:id(),group:null,title:n.title.slice(0,74)+" 副本",
      asset_id:n.asset_id && !["mock","generated","local"].includes(assets.get(n.asset_id)?.origin || "") ? n.asset_id : null}
    const wires=current.edges.filter(e=>e.target===key).map(e=>({...e,target:card.id}))
    change(f=>insert(f,card,{x:p.x+34,y:p.y+cardHeight+80},wires))
    placed(card.id)
  }
  function addCut(asset:Asset) {
    if (!canCut(asset)) {notify("请选择至少 1 秒、有原件的视频");return}
    if (live.current.document.cuts.length>=60) {notify("草稿最多可放 60 段");return}
    const cut={id:id(),asset_id:asset.id,offset:0,duration:Math.round(asset.duration!*1000)/1000}
    update(d=>({...d,cuts:[...d.cuts,cut]}))
    setTray(cut.id)
    dismiss()
  }
  const edit=useCallback((key:string,patch:Partial<Card>,merge?:string)=>{
    update(d=>({...d,nodes:d.nodes.map(n=>n.id===key?{...n,...patch}:n)}),merge)
  },[update])
  function propose(cards:Card[]) {
    if(files.busy){notify("请先等待文件导入完成");return}
    if(cards.some(hidden)){notify("请先展开分组，选择要使用的节点");return}
    if(cards.length>8 || cards.some(n=>n.kind!==cards[0].kind)){
      notify("一次可选择 1 至 8 张同类型卡片，也可以取消选择，从一句话开始")
      return
    }
    dismiss()
    setProposal(cards)
  }
  function requestRemoval(keys:string[]) {
    const missing=new Set(doc.nodes.filter(n=>resolveTool(tools,n).readonly).map(n=>n.id))
    if(keys.some(k=>missing.has(k)) || doc.edges.some(e=>keys.includes(e.source)&&missing.has(e.target))){
      notify("所选节点包含只读工具或其输入，请恢复对应版本后再移出")
      return
    }
    setRemoving(keys)
  }
  function act(action:Action,key:string) {
    const card=doc.nodes.find(n=>n.id===key)
    if (!card) return
    const output=assets.get(card.asset_id || "")
    select([key])
    dismiss()
    switch(action) {
      case "duplicate": guard(()=>duplicate(key));break
      case "delete": requestRemoval([key]); break
      case "details": setDetails(card);break
      case "propose": propose([card]);break
      case "versions": show("versions");break
      case "upload": files.choose(card);break
      case "open": if (output) setDisplay([output]);break
      case "cut": if (output) addCut(output);break
      case "file": if (output) file(output);break
      case "branch": {
        const p=layout.positions[key]
        const position={x:p.x+cardWidth+128,y:p.y}
        const at=api.flowToScreenPosition({x:p.x+cardWidth+26,y:p.y+65})
        setPopup({at,position,source:key})
        break
      }
    }
  }
  function template(item:"pair"|"story"|WorkflowTemplate) {
    guard(()=>{
      const t=typeof item==="string"?builtin(live.current,tools,item):item
      const {next,nodes}=instantiate(live.current,t,center())
      change(()=>next)
      dismiss();select([])
      requestAnimationFrame(()=>void api.fitView({...fitOptions,nodes}))
    })
  }
  function saveTemplate(title:string) {
    const fragment=capture(live.current,selection,title)
    update(d=>({...d,templates:[...d.templates,fragment]}))
    setNaming(undefined)
    notify("已存入本项目的工作流模板")
  }
  function deleteTemplate(key:string) {
    update(d=>({...d,templates:d.templates.filter(t=>t.id!==key)}))
    notify("模板已移除，可撤销。画布节点保持不变")
  }
  const group=selected[0]?.group && selected.every(n=>n.group===selected[0].group) ? selected[0].group : null
  function setGroup(name?:string) {
    const key=name?group||id():null
    update(d=>{
      const names={...d.groups}
      if(key && name)names[key]=name
      const nodes=d.nodes.map(n=>selection.includes(n.id)?{...n,group:key}:n)
      const groups=Object.fromEntries(Object.entries(names).filter(([k])=>nodes.some(n=>n.group===k)))
      return {...d,groups,nodes}
    })
    setNaming(undefined)
  }
  function addAsset(asset:Asset) {
    guard(()=>{
      const card=makeCard(doc,tools[asset.kind],asset.name)
      change(f=>insert(f,{...card,asset_id:asset.id},origin()))
      placed(card.id)
    })
  }
  function useVersion(a:Asset) {
    if(single)update(d=>withAsset(d,tools,single.id,a))
    setDisplay([]);dismiss()
  }

  const modal=!!(proposal||details||help||removing.length||naming||display.length||runs.review||filing||panel==="tools")
  useEffect(()=>{
    const name=document.title
    document.title=doc.title+" · 映作自由画布"
    return ()=>{document.title=name}
  },[doc.title])
  useEffect(()=>{
    const typing=(target:EventTarget|null)=>target instanceof HTMLElement &&
      !!target.closest("input,textarea,select,[contenteditable=true]")
    function keys(e:KeyboardEvent) {
      if(modal || document.querySelector('[aria-modal="true"],.fc-modal') || e.isComposing) return
      const mod=e.ctrlKey||e.metaKey
      const key=e.key.toLowerCase()
      if(mod && key==="s"){e.preventDefault();void store.flush().catch(()=>undefined);return}
      if(typing(e.target)) return
      if(key==="escape"){dismiss();setTray(undefined);select([]);return}
      if(mod && (key==="z"||key==="y")){e.preventDefault();dismiss();moveHistory(e.shiftKey||key==="y");return}
      if(mod && key==="d" && single){e.preventDefault();guard(()=>duplicate(single.id));return}
      if((key==="delete"||key==="backspace") && selected.length){e.preventDefault();requestRemoval(selection)}
      if(key==="?" && !mod)setHelp(true)
    }
    function paste(e:ClipboardEvent) {
      if(modal || document.querySelector(".fc-modal") || typing(e.target) || !e.clipboardData)return
      const filesToAdd=Array.from(e.clipboardData.files)
      const text=e.clipboardData.getData("text/plain")
      if(filesToAdd.length){e.preventDefault();void files.addFiles(filesToAdd,origin())}
      else if(text.trim()){
        e.preventDefault()
        if(text.length>6000){notify("单张文本卡最多可写 6000 字，请分段粘贴");return}
        add(tools.text,text,origin())
      }
    }
    window.addEventListener("keydown",keys)
    window.addEventListener("paste",paste)
    return ()=>{window.removeEventListener("keydown",keys);window.removeEventListener("paste",paste)}
  })
  const compared=selected.flatMap(n=>assets.get(n.asset_id||"")||[])
  const matchVersion=panel==="versions" ? single : undefined
  const panelOpen=panel && (!["versions","inputs"].includes(panel)||single)
  const affected=doc.nodes.filter(n=>!removing.includes(n.id) && doc.edges.some(e=>removing.includes(e.source)&&e.target===n.id))

  return <main className={"fc-root fc-ui"+(light?" light":"")+(tray!=null?" with-tray":"")} aria-label="映作自由画布"
    onDragOver={e=>{if(e.dataTransfer.types.includes("Files")){e.preventDefault();setEntering(!modal)}}}
    onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))setEntering(false)}}
    onDrop={e=>{
      e.preventDefault();setEntering(false)
      if(modal)return
      const p=api.screenToFlowPosition({x:e.clientX,y:e.clientY})
      void files.addFiles(Array.from(e.dataTransfer.files),{x:p.x-cardWidth/2,y:p.y-cardHeight/2})
    }}>
    <input hidden type="file" ref={files.input} onChange={e=>void files.selected(Array.from(e.target.files||[]))}/>
    <CanvasFlow project={project} store={store} tools={tools} runs={runs} selected={selection}
      select={select} edit={edit} act={act} menu={menu} dismiss={dismiss} connect={link} notify={notify} light={light}>
      {single && singleTool && !singleTool.readonly && single.kind!=="text" && !popup && !panelOpen && tray==null &&
        <CardEditor key={single.id} frame={frame} project={project} catalog={catalog} node={single} tool={singleTool}
          assets={assets} edit={(patch,key)=>edit(single.id,patch,key)} wires={edges=>update(d=>({...d,edges}))}
          locate={locate} chooseInput={()=>{setOutgoing(false);show("inputs")}}
          busy={runs.running} preview={()=>void runs.inspect(single.id)}/>}
    </CanvasFlow>
    {!doc.nodes.length && !popup && <Starter tools={tools} pick={add} upload={choose} templates={()=>toggle("templates")}/>}
    <Chrome panel={panel} toggle={toggle} store={store} project={project} running={runs.running}
      propose={()=>propose(selected)}
      tray={tray!=null} cut={()=>{dismiss();setTray(tray==null?"":undefined)}}
      help={()=>setHelp(true)} studio={()=>void go("/studio")} upload={choose} light={light}
      theme={()=>{localStorage.setItem("canvas.theme",light?"dark":"light");setLight(!light)}}/>
    {tray!=null && <CutTray key={tray} initialFocus={tray} project={project} store={store} assets={assets}
      current={assets.get(single?.asset_id || "")} add={addCut} view={a=>setDisplay([a])}
      close={()=>setTray(undefined)} studio={()=>void go("/studio?panel=edit")}/>}
    {selected.length>1 && <MultiSelect size={selected.length} remove={()=>requestRemoval(selection)} group={()=>setNaming("group")}
      propose={selected.some(hidden)?undefined:()=>propose(selected)} template={readonly?undefined:()=>setNaming("template")}
      ungroup={group?()=>setGroup():undefined}
      compare={compared.length===2 && selected.length===2 ? ()=>setDisplay(compared):undefined}/>}
    {popup && <Popover at={popup.at}><ToolList tools={tools} from={source} pick={add}
      upload={source?undefined:choose} connect={source?()=>{setOutgoing(true);show("inputs")}:undefined}/></Popover>}
    {panel==="tools" && <ToolDirectory tools={tools} pick={add} close={dismiss}/>}
    {panelOpen && panel && panel!=="tools" && <Drawer title={matchVersion?matchVersion.title+" · 历史版本":titles[panel]} close={dismiss}
      right={panel==="tasks"||panel==="versions"}>
      {panel==="projects" && <Projects catalog={catalog} project={project} open={open} create={create}
        bundle={files.bundle} restore={()=>files.choose("bundle")} busy={creating||!!files.busy}/>}
      {panel==="quick" && <ToolList tools={tools} pick={add} upload={choose}/>}
      {panel==="templates" && <Templates tools={tools} choose={template} saved={doc.templates} remove={deleteTemplate}/>}
      {panel==="inputs" && single && <ConnectionList graph={doc} tools={tools} card={single}
        outgoing={outgoing} wire={link} add={()=>show("quick")}/>}
      {(panel==="assets" || panel==="versions") && <Assets key={panel+(matchVersion?.id||"")} project={project} items={runs.assets}
        card={matchVersion || undefined} add={addAsset} select={singleTool?.readonly?undefined:useVersion} library={files.addSource} display={setDisplay} upload={choose}/>}
      {panel==="tasks" && <Tasks runs={runs.runs} locate={locate} history={()=>show("assets")} recover={runs.recover} running={runs.running}
        studio={()=>void go("/studio?panel=tasks")} tools={tools}/>}
    </Drawer>}
    {help && <Help close={()=>setHelp(false)}/>}
    {details && <MissingToolDialog card={details} asset={assets.get(details.asset_id||"")}
      close={()=>setDetails(undefined)} reuse={a=>{setDetails(undefined);addAsset(a)}}/>}
    {proposal && <ProposalDialog sources={proposal} store={store} project={project} tools={tools} assets={runs.assets}
      origin={origin} close={()=>setProposal(undefined)} applied={nodes=>{
        setProposal(undefined)
        setTray(undefined)
        select([])
        requestAnimationFrame(()=>void api.fitView({...fitOptions,nodes:[...proposal,...nodes]}))
        notify("已添加 "+nodes.length+" 个节点，可整体撤销。尚未运行任何节点。")
      }}/>}
    {filing && <FileDialog project={project} asset={filing} close={()=>file(undefined)} done={name=>{
      file(undefined)
      void cache.invalidateQueries({queryKey:["canvas-edit",project]})
      void cache.invalidateQueries({queryKey:["canvas-library",project]})
      notify("已保存「"+name+"」 · 可在导演工作台素材库中锁定")
    }}/>}
    {naming && <GroupDialog name={group?doc.groups[group]:naming==="template"?"我的工作流 "+(doc.templates.length+1):"分组 "+(Object.keys(doc.groups).length+1)}
      template={naming==="template"} graph={doc} selection={selection}
      save={naming==="template"?saveTemplate:setGroup} close={()=>setNaming(undefined)}/>}
    {removing.length>0 && <RemoveDialog nodes={doc.nodes.filter(n=>removing.includes(n.id))} downstream={affected}
      close={()=>setRemoving([])} remove={()=>{
        change(f=>removeNodes(f,removing));select([]);dismiss();setRemoving([])
      }}/>}
    {display.length>0 && <MediaDialog title={display.length>1?"版本对比":display[0].name}
      items={display} assets={assets} project={project} close={()=>setDisplay([])} use={matchVersion && !singleTool?.readonly?useVersion:undefined}/>}
    <PreviewDialog runs={runs} project={project} tools={tools} assets={assets} catalog={catalog}/>
    {entering && <div className="fc-drop"><Upload/>松开放入画布</div>}
    {(toast||files.busy||runs.historyError) && <div className="fc-toast" role="status">
      {files.busy && <LoaderCircle className="animate-spin"/>}{files.busy||toast||runs.historyError}
      {toast && <button aria-label="关闭提示" onClick={()=>setToast("")}><X size={14}/></button>}
      {runs.historyError && <button onClick={()=>void runs.reload()}>重试</button>}
    </div>}
  </main>
}
