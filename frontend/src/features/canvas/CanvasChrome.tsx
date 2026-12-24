import { useState } from "react"
import {
  Blocks, Check, ChevronDown, CircleHelp, Clapperboard, Cloud, FileText, Film, FolderOpen, Images,
  ImagePlus, Layers2, ListChecks, LoaderCircle, Moon, Plus, Redo2, Scissors, Sparkles, Sun, Undo2, Upload, WandSparkles, X,
} from "lucide-react"
import { Landscape } from "./CanvasCard"
import { downloadDraft, type Tools, type Tool } from "./model"
import type { CanvasDocument } from "./useDocument"
import type { Panel } from "./CanvasPanels"

export function Starter({tools, pick, upload, templates}: {
  tools: Tools; pick: (tool:Tool)=>void; upload:()=>void; templates:()=>void
}) {
  return <div className="fc-starter">
    <div className="fc-stack" aria-hidden="true">
      <div><FileText/><i/><i/><i/></div>
      <div><Landscape/></div>
      <div><Film/><i/><i/></div>
    </div>
    <h1>双击画布，开始创作</h1>
    <p>也可以直接拖入图片或视频，拉线探索不同的镜头</p>
    <div className="fc-quick">
      <button onClick={()=>pick(tools.text)}><FileText/>文本</button>
      <button onClick={()=>pick(tools.image)}><ImagePlus/>图片</button>
      <button onClick={()=>pick(tools.video)}><Film/>视频</button>
      <button onClick={upload}><Upload/>上传</button>
    </div>
    <button className="fc-sample" onClick={templates}><Layers2/>从工作流模板开始</button>
  </div>
}

type Props = {
  project: string; store: CanvasDocument; panel?: Panel; toggle:(name:Panel)=>void
  running:boolean; studio:()=>void; upload:()=>void; help:()=>void
  light:boolean; theme:()=>void; tray:boolean; cut:()=>void; propose:()=>void
}

export function Chrome({project,store,panel,toggle,running,studio,upload,help,light,theme,tray,cut,propose}: Props) {
  const [naming,setNaming]=useState(false)
  const title=store.frame.document.title
  const status={clean:"已保存",dirty:"待保存",saving:"保存中",failed:"保存失败",conflict:"保存冲突"}[store.status]
  const retry=()=>void store.flush().catch(()=>undefined)
  const ready = store.status==="clean"
  return <>
    <div className="fc-top">
      <div className="fc-float fc-project">
        <button aria-label="项目列表" title="项目列表" aria-pressed={panel==="projects"} onClick={()=>toggle("projects")}>
          <i><Clapperboard/></i><b>映作</b><ChevronDown size={13}/></button>
        <em/>
        {naming ? <input autoFocus aria-label="画布名称" defaultValue={title} maxLength={80}
          onFocus={e=>e.target.select()} onBlur={e=>{
            const value=e.target.value.trim()
            if(value && value!==title)store.update(d=>({...d,title:value}))
            setNaming(false)
          }} onKeyDown={e=>{
            if(e.key==="Enter"&&!e.nativeEvent.isComposing)e.currentTarget.blur()
            if(e.key==="Escape"){e.currentTarget.value=title;e.currentTarget.blur()}
          }}/> : <button className="fc-title" title="重命名画布" onClick={()=>setNaming(true)}>{title}</button>}
        <button title={status} aria-label={status} onClick={retry} className={"fc-save "+store.status}>
          {ready?<Cloud size={16}/>:["failed","conflict"].includes(store.status)?<X size={16}/>:<LoaderCircle className="animate-spin" size={16}/>}
          <small>{status}</small>
        </button>
      </div>
      <div className="fc-float fc-history">
        <button title="撤销" disabled={!store.canUndo} onClick={()=>store.moveHistory(false)}><Undo2/></button>
        <button title="重做" disabled={!store.canRedo} onClick={()=>store.moveHistory(true)}><Redo2/></button>
      </div>
      <div className="fc-float fc-right">
        <button title={light?"深色模式":"浅色模式"} onClick={theme}>{light?<Moon/>:<Sun/>}</button>
        <button title="任务" aria-pressed={panel==="tasks"} onClick={()=>toggle("tasks")}>
          {running?<LoaderCircle className="animate-spin"/>:<ListChecks/>}<span>任务</span></button>
        <button title="剪辑草稿" aria-pressed={tray} onClick={cut}>
          <Scissors/><span>剪辑{store.frame.document.cuts.length>0 && " · "+store.frame.document.cuts.length}</span></button>
        <button className="fc-primary" title="导演工作台" onClick={studio}><Sparkles/><span>导演工作台</span></button>
      </div>
    </div>
    <nav className="fc-float fc-toolbar" aria-label="画布工具">
      <button title="添加节点" aria-label="添加节点" aria-pressed={panel==="quick"} onClick={()=>toggle("quick")} className="fc-primary"><Plus/></button>
      <button title="上传素材" aria-label="上传素材" onClick={upload}><Upload/><small>上传</small></button>
      <button title="素材历史" aria-label="素材历史" aria-pressed={panel==="assets"} onClick={()=>toggle("assets")}><Images/><small>素材</small></button>
      <button title="工作流模板" aria-label="工作流模板" aria-pressed={panel==="templates"} onClick={()=>toggle("templates")}><Blocks/><small>模板</small></button>
      <button title="导演提案" aria-label="导演提案" onClick={propose}><WandSparkles/><small>提案</small></button>
      <em/><button title="全部功能" aria-label="全部功能" aria-pressed={panel==="tools"} onClick={()=>toggle("tools")}><FolderOpen/><small>工具</small></button>
    </nav>
    <button className="fc-float fc-help" onClick={help} title="画布操作"><CircleHelp/></button>
    {store.error && <div className="fc-error" role="alert"><strong>{store.error}</strong>
      <button onClick={()=>downloadDraft(project,store.live.current)}>下载草稿</button>
      {store.status==="failed" ? <button onClick={retry}>重试</button> :
        <button onClick={()=>location.reload()}>重新加载</button>}</div>}
  </>
}

export function MultiSelect({size, remove, compare, group, ungroup,template,propose}: {
  size:number; remove:()=>void; compare?:()=>void; group:()=>void; ungroup?:()=>void;template?:()=>void;propose?:()=>void
}) {
  return <div className="fc-float fc-multiple"><span><Check/>{size} 项</span>
    {compare && <button onClick={compare}>对比</button>}
    {propose && <button onClick={propose}>选区提案</button>}
    <button onClick={group}>{ungroup?"编辑分组":"打组"}</button>
    {ungroup && <button onClick={ungroup}>取消分组</button>}
    {template && <button onClick={template}>存为模板</button>}
    <button onClick={remove}>移出</button>
  </div>
}
