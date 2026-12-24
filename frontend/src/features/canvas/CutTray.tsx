import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { ArrowLeft, ArrowRight, ChevronDown, Film, GripVertical, LoaderCircle, Plus, Scissors, X } from "lucide-react"
import { call, type Adoption, type AssemblyDraft } from "../studio/client"
import { Modal } from "./Modal"
import { Media } from "./CanvasCard"
import {
  canvasPath, errorMessage, type Asset, type DraftCut, type Ratio,
} from "./model"
import type { CanvasDocument } from "./useDocument"

type Summary = {
  project_revision:number; ratio:Ratio; flexible_ratio:boolean
  shots:Array<{index:number;title:string;duration:number;locked:boolean;version?:number}>
}
type Request = {
  project_revision:number;revision:number;ratio:Ratio;cut_id?:string;scene_index?:number
}
type Result = {confirmation:string;label:string} & (
  {mode:"assemble";draft:AssemblyDraft} | {mode:"replace";proposal:Adoption;related:number[]}
)

const round = (n:number)=>Math.round(n*1000)/1000
export function canCut(asset?:Asset):asset is Asset {
  return asset?.kind==="video" && !!asset.key && (asset.duration || 0)>=1
}

function sourceRatio(asset?:Asset) {
  const [w,h]=asset?.size.split("×").map(Number)||[]
  if(!w||!h) return asset?.ratio
  return w===h?"1:1":w>h?"16:9":"9:16"
}

function Seconds({label, value, min, max, save}: {
  label:string;value:number;min:number;max:number;save:(value:number)=>void
}) {
  const [text,setText]=useState<string>()
  return <label>{label}
    <input aria-label={label} type="number" min={min} max={max} step={.001} value={text ?? value}
      onChange={e=>setText(e.target.value)}
      onBlur={()=>{
        if(text && Number.isFinite(Number(text)))save(round(Math.max(min, Math.min(max, +text))))
        setText(undefined)
      }} onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur()}}/>秒</label>
}

function Impact({data}: {data:Result}) {
  if(data.mode==="assemble"){
    const draft=data.draft
    return <>
      <p>将创建 {draft.shots.length} 镜，剪辑时长 {draft.duration} 秒，画幅 {draft.settings.ratio}。确认后写入正式分镜、原片版本和剪辑顺序。</p>
      <ol className="fc-impact">{draft.cuts.map((cut,i)=><li key={i}><b>{i+1} · {draft.shots[i].title}</b>
        <span>{cut.clip_in}–{round(cut.clip_in+cut.duration)} 秒</span></li>)}</ol>
      {draft.notes.map(note=><p key={note}>{note}</p>)}
    </>
  }
  const {proposal:p,related}=data
  return <>
    <p>仅替换第 {p.scene_index} 镜{p.previous ? "的 v"+p.previous : ""}。从「{p.source}」取 {p.offset}–{p.end} 秒，沿用正式镜头时长，原版本保留。</p>
    {!!p.edit_changes?.length && <ol className="fc-impact">{p.edit_changes.map(c=><li key={c.position}>
      <b>同步剪辑第 {c.position} 段</b><span>入点 {c.previous_in} → {c.clip_in} 秒</span></li>)}</ol>}
    {!!related.length && <p>第 {related.join("、")} 镜也使用同一原片，这些镜头保持不变。</p>}
    {!!Object.keys(p.invalidated).length && <p>相关审片、时间线和导出结果将标记为待更新。</p>}
  </>
}

export function CutTray({project,store,assets,current,add,close,studio,view,initialFocus}: {
  project:string;store:CanvasDocument;assets:Map<string,Asset>;current?:Asset
  add:(asset:Asset)=>void;close:()=>void;studio:()=>void;view:(a:Asset)=>void;initialFocus:string
}) {
  const path=canvasPath(project)+"/edit"
  const summary=useQuery({queryKey:["canvas-edit",project],queryFn:()=>call<Summary>(path),staleTime:0,gcTime:0})
  const {cuts}=store.frame.document
  const [focus,setFocus]=useState(initialFocus)
  const [ratio,setRatio]=useState<Ratio>()
  const [scene,setScene]=useState(0)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState("")
  const [quote,setQuote]=useState<{request:Request;result:Result}>()
  const index=Math.max(0,cuts.findIndex(c=>c.id===focus))
  const cut=cuts[index]
  const item=assets.get(cut?.asset_id)
  const state=summary.data
  const replace=!!state?.shots.length
  const aspect=(state?.flexible_ratio ? ratio||sourceRatio(assets.get(cuts[0]?.asset_id)) : undefined) || state?.ratio
  const length=round(cuts.reduce((sum,c)=>sum+c.duration,0))
  function set(next:DraftCut[]) {
    store.update(doc=>({...doc,cuts:next}))
    setError("")
  }
  function modify(changes:Partial<DraftCut>) {
    set(cuts.map(c=>c.id===cut.id?{...c,...changes}:c))
  }
  function move(from:number,to:number) {
    if(from<0 || to<0 || from===to || from>=cuts.length || to>=cuts.length)return
    const next=cuts.slice()
    next.splice(to,0,...next.splice(from,1))
    set(next)
    setFocus(next[to].id)
  }

  async function preview() {
    if(!state || !aspect || !cut)return
    setError("");setBusy(true)
    try {
      const {revision}=await store.flush()
      const request={revision,project_revision:state.project_revision,ratio:aspect,
        ...(replace ? {scene_index:scene,cut_id:cut.id}:{})}
      const result=await call<Result>(path+"/preview",request)
      setQuote({request,result})
    }catch(e){setError(errorMessage(e));void summary.refetch()}
    finally{setBusy(false)}
  }
  async function commit() {
    if(!quote || busy)return
    setBusy(true)
    try{
      if(!store.atRevision(quote.request.revision))throw new Error("剪辑草稿已更改，请重新预览")
      await call(path+"/apply",quote.request,quote.result.confirmation)
      setQuote(undefined)
      studio()
    }catch(e){setError(errorMessage(e));setQuote(undefined);void summary.refetch()}
    finally{setBusy(false)}
  }
  return <section className="fc-tray" aria-label="剪辑草稿">
    <div className="fc-tray-heading"><b><Scissors/>剪辑草稿</b>
      <small>{cuts.length} 段 · {length} 秒</small>
      {canCut(current) && <button onClick={()=>add(current)}><Plus/>加入选中视频</button>}
      <span/>
      <button title="打开正式剪辑台" onClick={studio}><Film/>剪辑台</button>
      <button aria-label="收起剪辑" onClick={close}><ChevronDown/></button>
    </div>
    <div className="fc-reel">
      {!cuts.length && <p className="fc-hint">选中有原件的视频，再点「加入剪辑」。可重复添加同一版，拖动片段调整顺序。</p>}
      {cuts.map((c,i)=>{
        const asset=assets.get(c.asset_id)
        return asset && <button key={c.id} draggable aria-pressed={i===index} aria-label={"第 "+(i+1)+" 段 "+asset.name}
          onDragStart={e=>e.dataTransfer.setData("application/x-yingzuo-cut",c.id)}
          onDragOver={e=>e.preventDefault()} onDrop={e=>{
            const key=e.dataTransfer.getData("application/x-yingzuo-cut")
            if(key){e.stopPropagation();e.preventDefault();move(cuts.findIndex(x=>x.id===key),i)}
          }}
          onClick={()=>setFocus(c.id)} onDoubleClick={()=>view(asset)}>
          <GripVertical/><Media asset={asset} project={project}/>
          <div><b>{i+1} · {asset.name}</b><small>{c.offset}–{round(c.offset+c.duration)} 秒</small></div>
        </button>
      })}
    </div>
    {cut && item && <div className="fc-tray-actions">
      <button title="片段前移" disabled={!index} onClick={()=>move(index,index-1)}><ArrowLeft/></button>
      <button title="片段后移" disabled={index===cuts.length-1} onClick={()=>move(index,index+1)}><ArrowRight/></button>
      <button title="移出剪辑" onClick={()=>set(cuts.filter(c=>c.id!==cut.id))}><X/></button>
      <Seconds key={cut.id+"in"} label="入点" value={cut.offset} min={0} max={round(item.duration!-1)}
        save={offset=>modify({offset,duration:Math.min(cut.duration,round(item.duration!-offset))})}/>
      <Seconds key={cut.id+"len"} label="时长" value={cut.duration} min={1} max={round(item.duration!-cut.offset)}
        save={duration=>modify({duration})}/>
      <span/>
      {replace && <select aria-label="目标镜头" value={scene} onChange={e=>setScene(+e.target.value)}>
        <option value={0}>选择替换镜头</option>
        {state?.shots.map(s=><option key={s.index} disabled={s.locked} value={s.index}>
          第 {s.index} 镜 · {s.duration} 秒 · {s.title}{s.locked?"（锁定）":""}</option>)}
      </select>}
      {!replace && state && <select aria-label="成片画幅" value={aspect} disabled={!state.flexible_ratio}
        onChange={e=>setRatio(e.target.value as Ratio)}>
        {["16:9","9:16","1:1"].map(r=><option key={r}>{r}</option>)}
      </select>}
      <button className="fc-primary" onClick={preview} disabled={!state||busy||(replace&&!scene)}>
        {busy && <LoaderCircle className="animate-spin"/>}{replace?"预览替换":"预览组片"}</button>
    </div>}
    {(error || summary.error) && <p role="alert" className="fc-warning">{error||summary.error?.message}</p>}
    {quote && <Modal title={replace?"确认替换目标镜头":"确认建立分镜"} close={()=>{if(!busy)setQuote(undefined)}}>
      <Impact data={quote.result}/>
      <div className="fc-pricing">只使用项目内原片，不会调用模型或自动导出。</div>
      <div className="fc-actions"><button disabled={busy} onClick={()=>setQuote(undefined)}>返回草稿</button>
        <button className="fc-primary" disabled={busy} onClick={commit}>{replace?"确认替换":"确认组片"}并打开剪辑台</button></div>
    </Modal>}
  </section>
}
