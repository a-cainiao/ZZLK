import { useState, type ReactNode } from "react"
import { useQuery } from "@tanstack/react-query"
import {
  ArrowRight, Check, ChevronRight, CircleAlert, CopyPlus, FileArchive, FilePlus2,
  GalleryVerticalEnd, History, ImagePlus, Layers, Link2, LoaderCircle, Plus,
  Search, Split, Trash2, Upload, Workflow, X,
} from "lucide-react"
import { call, referenceUrl, type Catalog } from "../studio/client"
import { cardIcons, DownloadLink, Media } from "./CanvasCard"
import { toolIcon } from "./toolEditors"
import { Modal } from "./Modal"
import {
  canvasPath, checkWire, labels, origins, resolveTool, versionsOf, type Asset, type Card, type Graph,
  type Point, type Recent, type Run, type Source, type Tool, type Tools, type WorkflowTemplate,
} from "./model"

export type Panel = "tools" | "quick" | "assets" | "templates" | "versions" | "projects" | "tasks" | "inputs"

export function Drawer({title, close, children, right}: {title: string; close:()=>void; children: ReactNode; right?: boolean}) {
  return <aside className={"fc-panel"+(right?" right":"")} aria-label={title}>
    <div className="fc-heading"><h2>{title}</h2><button aria-label="关闭面板" onClick={close}><X/></button></div>
    <div className="fc-scroll">{children}</div>
  </aside>
}

function ToolButton({tool, pick}: {tool:Tool; pick:()=>void}) {
  const Icon = toolIcon(tool)
  return <button className="fc-row" onClick={pick} disabled={!!tool.unavailable} aria-label={tool.label}>
    <i className={"fc-symbol "+tool.output}><Icon/></i><div><b>{tool.label}</b>
      <small>{tool.unavailable || tool.description}</small></div><ChevronRight/></button>
}

const match=(t:Tool, query:string)=>[t.id,t.label,t.description,t.category,
  ...(t.targets||[]).map(p=>"ComfyUI "+p.name)].join(" ").toLowerCase().includes(query.trim().toLowerCase())

export function ToolDirectory({tools,pick,close}: {tools:Tools;pick:(tool:Tool)=>void;close:()=>void}) {
  const [term,setTerm]=useState("")
  const visible=Object.values(tools).filter(t=>match(t,term))
  const choices=visible.filter(t=>!t.unavailable)
  return <Modal title="全部功能" wide close={close}>
    <div className="fc-directory">
      <label className="fc-search"><Search size={16}/>
        <input autoFocus value={term} placeholder="搜索功能" aria-label="搜索功能" onChange={e=>setTerm(e.target.value)}
          onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&choices.length===1)pick(choices[0])}}/>
        {term && <button aria-label="清空搜索" onClick={()=>setTerm("")}><X size={14}/></button>}
      </label>
      {Array.from(new Set(visible.map(t=>t.category))).map(cat=>
        <section key={cat}><h3>{cat}</h3>
          <div>{visible.filter(t=>t.category===cat).map(t=>
            <ToolButton key={t.id} tool={t} pick={()=>pick(t)}/>)}</div>
        </section>)}
      {!visible.length && <p className="fc-hint">没有匹配的功能，换一个关键词试试</p>}
    </div>
  </Modal>
}

export function ToolList({tools, pick, from, upload, connect}: {
  tools: Tools; pick: (tool: Tool) => void; from?: Card; upload?: () => void; connect?: () => void
}) {
  const [term,setTerm] = useState("")
  const list = Object.values(tools).filter(t => (!from || t.inputs[from.kind]) && match(t,term))
  return <>
    {!from && <label className="fc-search"><Search size={15}/><input autoFocus value={term}
      placeholder="搜索功能" aria-label="搜索功能" onChange={e=>setTerm(e.target.value)}/></label>}
    {from && <h3>从「{from.title}」继续</h3>}
    {Array.from(new Set(list.map(t=>t.category))).map(cat=>
      <div key={cat}>{!from && <h3>{cat}</h3>}
        {list.filter(t=>t.category===cat).map(t=><ToolButton key={t.id} tool={t} pick={()=>pick(t)}/>)}</div>)}
    {!list.length && <p className="fc-hint">没有匹配的功能</p>}
    {connect && <button className="fc-row fc-alt" onClick={connect}><Link2/>连接已有节点</button>}
    {upload && !term && <button className="fc-row fc-alt" onClick={upload}><Upload/>上传图片或视频</button>}
  </>
}

export function Popover({at, children}: {at: Point; children: ReactNode}) {
  return <div role="dialog" aria-label="添加节点" className="fc-popover" style={{
    left: Math.max(8,Math.min(window.innerWidth - 295,at.x)),
    top: Math.max(8,Math.min(window.innerHeight - 432,at.y)),
  }}>{children}</div>
}

export function ConnectionList({graph,tools,card,outgoing,wire,add}: {
  graph:Graph;tools:Tools;card:Card;outgoing:boolean;wire:(from:Card,to:Card)=>void;add:()=>void
}) {
  const options = graph.nodes.filter(n=>!checkWire(graph, tools, outgoing?card.id:n.id, outgoing?n.id:card.id))
  return <>
    <p className="fc-hint">{outgoing ? "为以下节点添加「"+card.title+"」作为输入" : "为「"+card.title+"」选择输入，按连接顺序使用"}</p>
    {options.map(n=>{
      const Icon=cardIcons[n.kind]
      return <button key={n.id} className="fc-row" onClick={()=>outgoing?wire(card,n):wire(n,card)}>
        <i className={"fc-symbol "+n.kind}><Icon/></i><div><b>{n.title}</b><small>{labels[n.kind]}{n.kind!=="text" && !n.asset_id && " · 待输入"}</small></div><Link2/>
      </button>})}
    {!options.length && <p className="fc-hint">没有可连接的节点</p>}
    <button className="fc-row fc-alt" onClick={add}><Plus/>添加节点</button>
  </>
}

export function Templates({choose,saved,remove,tools}: {
  choose:(item:"pair"|"story"|WorkflowTemplate)=>void;saved:WorkflowTemplate[];remove:(key:string)=>void;tools:Tools
}) {
  return <>
    <p className="fc-hint">添加可编辑的节点和连线。放置模板不会发起生成。</p>
    <button className="fc-row" onClick={()=>choose("pair")}>
      <i className="fc-symbol video"><Split/></i><div><b>一图两种运镜</b><small>图片 → 固定镜头 / 推进镜头</small></div><Plus/></button>
    <button className="fc-row" onClick={()=>choose("story")}>
      <i className="fc-symbol text"><Workflow/></i><div><b>从文字到视频</b><small>文本 → 图片 → 视频</small></div><Plus/></button>
    <h3>项目模板</h3>
    {saved.length===0 && <p className="fc-hint">框选两个或更多节点，点「存为模板」即可在这个项目里反复使用。</p>}
    {saved.map(t=>{
      const missing = t.nodes.map(n=>resolveTool(tools,n)).find(tool=>tool.readonly)
      return <div className="fc-template" key={t.id}>
      <button className="fc-row" disabled={!!missing} onClick={()=>choose(t)}>
        <i className="fc-symbol"><Workflow/></i><div><b>{t.title}</b><small>{missing ? missing.unavailable+" · 只读" :
          t.nodes.length+" 个节点 · "+t.edges.length+" 条连线"}</small></div><Plus/>
      </button>
      {!missing && <button title={"移除模板 "+t.title} onClick={()=>remove(t.id)}><Trash2/></button>}
    </div>})}
  </>
}

export function Projects({catalog, project, open, create, bundle, restore, busy}: {
  catalog: Catalog; project:string; open:(id:string)=>void; create:()=>void; bundle:()=>void; restore:()=>void; busy:boolean
}) {
  const recent = useQuery({queryKey:["canvases"],queryFn:()=>call<Recent[]>("/canvases"),staleTime:0})
  const old = catalog.projects.filter(p=>!recent.data?.some(r=>r.id===p.id))
  return <>
    <button className="fc-primary fc-wide" disabled={busy} onClick={create}><FilePlus2/>新建画布</button>
    <div className="fc-columns"><button onClick={restore} disabled={busy}><Upload/>导入工程包</button>
      <button onClick={bundle} disabled={busy}><FileArchive/>导出工程包</button></div>
    <h3>最近画布</h3>
    {recent.error && <p className="fc-warning">{recent.error.message}</p>}
    {recent.data?.map(item=><button key={item.id} className="fc-row" disabled={busy} aria-current={item.id===project} onClick={()=>open(item.id)}>
      <Layers/><div><b>{item.title}</b><small>{item.count} 个节点 · {new Date(item.updated).toLocaleString()}</small></div>
      {item.id===project && <Check/>}
    </button>)}
    {recent.data && !!old.length && <><h3>工作台项目</h3>
      <p className="fc-hint">打开后可从素材面板选取已有图片和视频，原分镜保持不变。</p>
      {old.map(item=><button key={item.id} disabled={busy} className="fc-row" aria-current={item.id===project} onClick={()=>open(item.id)}>
        <GalleryVerticalEnd/><b>{item.title}</b><ArrowRight/></button>)}</>}
  </>
}

function StudioSources({project, add}: {project: string; add:(s:Source)=>void}) {
  const library = useQuery({queryKey:["canvas-library",project],queryFn:()=>call<Source[]>(canvasPath(project)+"/library"),staleTime:0})
  return <>
    <h3>工作台素材</h3>
    {library.error && <p className="fc-warning">{library.error.message}</p>}
    {library.data?.length===0 && <p className="fc-hint">项目中还没有工作台素材</p>}
    {library.data?.map(s=><button className="fc-row" key={s.key} onClick={()=>add(s)}>
      {s.kind==="image" ? <img src={referenceUrl(project,s.key)} loading="lazy" alt=""/> : <GalleryVerticalEnd/>}
      <div><b>{s.name}</b><small>{labels[s.kind]} · 放入画布</small></div><Plus/></button>)}
  </>
}

export function Assets({project,items,card,upload,add,select,display,library}: {
  project:string;items:Asset[];card?:Card;upload:()=>void;add:(a:Asset)=>void;select?: (a:Asset)=>void
  display:(items:Asset[])=>void;library:(s:Source)=>void
}) {
  const [compare, setCompare] = useState<Asset[]>([])
  const list = card ? versionsOf(card,items) : items
  const flip = (a:Asset)=>setCompare(prev=>prev.includes(a)?prev.filter(t=>t!==a):[...prev.slice(-1),a])
  return <>
    {card ? <p className="fc-hint">{select ? "切换显示版本只改变本卡。已连接的下游继续引用原版本。" :
        "缺少工具，原卡只读。可将任一版本作为独立节点放入画布。"}</p> :
      <button className="fc-primary fc-wide" onClick={upload}><ImagePlus/>上传本地素材</button>}
    {list.length>1 && <button className="fc-wide fc-secondary" disabled={compare.length!==2} onClick={()=>display(compare)}>对比所选版本（{compare.length}/2）</button>}
    {!card && <h3>画布历史</h3>}
    {!list.length && <p className="fc-hint">上传或生成的素材会保存在这里</p>}
    {list.slice().reverse().map((a,i)=><div className="fc-asset-row" key={a.id}>
      <button className="fc-thumb" onClick={()=>display([a])} title="查看原件">
        <Media project={project} asset={a} poster={items.find(p=>p.id===a.inputs[0])}/></button>
      <div><b>{card ? "v"+(list.length-i)+" · " : ""}{a.name}</b>
        <small>{origins[a.origin]} · {new Date(a.created).toLocaleTimeString()}</small>
        {a.prompt && <small title={a.prompt}>{a.prompt}</small>}
        <div className="fc-inline">
          {card && select ? <button disabled={card.asset_id===a.id} onClick={()=>select(a)}>{card.asset_id===a.id?<><Check/>当前</>:"使用此版"}</button>
            :<button onClick={()=>add(a)}><CopyPlus/>放入画布</button>}
          {a.key && <DownloadLink asset={a} project={project}/>}
          {list.length>1 && <button aria-pressed={compare.includes(a)} onClick={()=>flip(a)}>对比</button>}
        </div>
      </div>
    </div>)}
    {!card && <StudioSources project={project} add={library}/>}
  </>
}

export function Tasks({runs,locate,history,studio,tools,recover,running}: {
  runs:Run[];locate:(id:string)=>void;history:()=>void;studio:()=>void;tools:Tools;recover:(id:string)=>void;running:boolean
}) {
  return <>
    {!runs.length && <p className="fc-hint">尚未运行任何节点。选中图片或视频，填写提示词后预览生成。</p>}
    {runs.map(r=><div key={r.id} className="fc-task">
      <button className="fc-row" onClick={()=>locate(r.node_id)}>
        {r.status==="running"?<LoaderCircle className="animate-spin"/>:r.status==="failed"?<CircleAlert/>:<Check/>}
        <div><b>{r.name}</b><small>{r.tool_version && tools[r.tool]?.version!==r.tool_version ? r.tool+" v"+r.tool_version+" · 只读" :
          r.target ? "本机 · "+r.target : tools[r.tool]?.executor==="media" ? r.real?"真实":"模拟" : "本地"} · {
          {running:"运行中",failed:"未完成",success:"完成"}[r.status]} · {new Date(r.created).toLocaleTimeString()}</small></div>
        <ChevronRight/></button>
      {r.detail && <p className="fc-hint">{r.detail}</p>}
      {!!r.recoverable && <button className="fc-row fc-alt" disabled={running} onClick={()=>recover(r.id)}>
        <History/>取回本机任务 · 不重复提交</button>}
    </div>)}
    <button className="fc-row fc-alt" onClick={history}><History/>查看全部结果</button>
    <button className="fc-row" onClick={studio}>在工作台核对任务与费用<ArrowRight/></button>
  </>
}
