import { Suspense, useState } from "react"
import { Check, CircleAlert, Film, LoaderCircle, Play, Sparkles } from "lucide-react"
import { useQuery } from "@tanstack/react-query"
import { DownloadLink, Media } from "./CanvasCard"
import {
  errorMessage, labels, modes, money, origins, type Asset, type Card, type Tools, type Preview, type Graph,
} from "./model"
import type { CanvasRuns } from "./useRuns"
import { assetKinds, call, type CardData, type Catalog, type Project } from "../studio/client"

import { browserEditor } from "./toolEditors"
import { Modal } from "./Modal"

function Budget({quote}: {quote: Preview}) {
  const unit = quote.kind + "s"
  return <div className="fc-pricing">
    <div><span>{quote.real ? "预计本次用量" : "本次费用"}</span>
      <strong>{!quote.real ? "¥0.00" : quote.kind==="image" ? "1 张 · 按供应商计费" : money(quote.estimate?.estimated_fen)}</strong></div>
    {!quote.real ? <p>模拟只验证工作流，不会请求外部模型或生成可下载原件。</p> :
      <>
        {quote.estimate && <p>生成 1 条视频，参考价格日期 {quote.estimate.price_date}。以实际账单为准。</p>}
        {quote.budget_fen!=null && <p>单次预算 {money(quote.budget_fen)}</p>}
        {Object.entries(quote.budgets).map(([scope, {limits, used}])=>{
          const amount = limits[unit], fee = quote.kind==="video" ? limits.video_fen : null
          const label = scope==="project" ? "项目" : scope==="session" ? "本次会话" : "导演任务"
          return (amount!=null || fee!=null) && <p key={scope}>{label}已用或预占
            {amount!=null && " · " + (used[unit]||0) + "/" + amount + (quote.kind==="video"?" 条":" 张")}
            {fee!=null && " · " + money(used.video_fen || 0) + "/" + money(fee)}</p>
        })}
        <p>将向模型服务发送提示词及所列参考图。确认后可能产生费用。</p>
      </>}
  </div>
}

export function PreviewDialog({runs, tools, project, catalog, assets}: {
  runs: CanvasRuns; tools: Tools; project: string; catalog: Catalog; assets: Map<string, Asset>
}) {
  const r = runs.review
  if (!r) return null
  const p = r.preview
  const local = p && (tools[p.tool].executor !== "media" || !!p.target)
  const render = p && browserEditor(tools[p.tool])
  const enabled = p && (p.kind === "image" ? catalog.media.images : catalog.media.videos)
  return <Modal title={(local ? "确认本地处理" : "生成预览")+(p ? " · "+p.name : "")} close={runs.close}>
    {!p && r.busy && <div className="fc-notice"><LoaderCircle className="animate-spin"/>正在核对输入与费用</div>}
    {p && <>
      {!local && <div className="fc-tabs">
        <button disabled={r.busy} aria-pressed={!r.real} onClick={()=>runs.inspect(r.node)}>模拟运行</button>
        <button disabled={r.busy || !enabled} title={!enabled ? "请先在导演工作台的设置中启用真实模型" : undefined}
          aria-pressed={r.real} onClick={()=>runs.inspect(r.node,true)}>真实生成{!enabled && " · 未启用"}</button>
      </div>}
      <div className="fc-quote">
        <strong>{p.model || "默认模型"}</strong>
        <span>{p.target ? [p.ratio,p.resolution,p.target.steps+" 步","种子 "+p.params.seed].join(" · ") :
          local ? tools[p.tool].label : [labels[p.kind],p.ratio,p.resolution,p.duration && p.duration+" 秒",
          p.kind==="video" && modes[p.mode]].filter(Boolean).join(" · ")}</span>
        <p>{p.prompt}</p>
        {p.inputs.length>0 && <div className="fc-previews">{p.inputs.map((key,i)=>{
          const asset = assets.get(key)
          return asset && <div key={key+i} title={asset.name}><Media asset={asset} project={project}/><small>{i+1}</small></div>
        })}</div>}
      </div>
      {p.target ? <div className="fc-pricing">项目服务器上的 ComfyUI · 本机队列
        <p>{p.target.models.join(" · ")}</p>
        {p.target.frames && <p>{p.target.frames} 帧 · {p.target.fps} fps · 静音</p>}
        <p>将提交提示词{p.inputs.length ? "和本次参考图":""}。占用本机算力，显存需求未知。不会切换到云模型。</p>
      </div> : render ? <>
        {!r.busy && <Suspense fallback={<LoaderCircle className="animate-spin"/>}><render.Preview quote={p}/></Suspense>}
        <div className="fc-pricing">{[p.params.theme,p.resolution,p.fps && p.fps+" fps",p.duration && p.duration+" 秒"].filter(Boolean).join(" · ")}
          <p>{render.processing}无模型请求 · ¥0.00</p>
          {r.busy && <progress max={1} value={r.progress||0}/>}
        </div></> :
        local ? <div className="fc-pricing">在项目服务器处理 1 {p.kind==="image"?"张图片":"段视频"} · 无外部请求 · ¥0.00</div> : <Budget quote={p}/>}
      {p.errors.map(t=><p key={t} className="fc-warning"><CircleAlert/>{t}</p>)}
    </>}
    {r.error && <p role="alert" className="fc-warning"><CircleAlert/>{r.error}</p>}
    <div className="fc-actions">
      <button onClick={runs.close}>{r.busy&&render?"停止绘制":"返回编辑"}</button>
      {r.error ? <button className="fc-primary" onClick={()=>runs.inspect(r.node, r.real)}>重新预览</button> :
        p && <button className="fc-primary" disabled={!p.confirmation || r.busy} onClick={runs.submit}>
          {r.busy ? <LoaderCircle className="animate-spin"/> : <Play/>}{p.target ? "提交本机队列" :
            render ? r.busy?"绘制中":render.confirm : local ? "确认处理" : r.real ? "确认付费生成" : "确认模拟"}</button>}
    </div>
  </Modal>
}

export function MediaDialog({title, items, project, assets, close, use}: {
  title: string; items: Asset[]; project: string; assets: Map<string, Asset>
  close: () => void; use?: (asset: Asset) => void
}) {
  return <Modal wide title={title} close={close}>
    <div className={"fc-display" + (items.length > 1 ? " compare" : "")}>
      {items.map((a,i)=><div key={a.id+i}>
        <div className="fc-stage"><Media asset={a} project={project} controls poster={assets.get(a.inputs[0])}/></div>
        <div className="fc-media-name"><strong>{items.length>1 && (i?"B · ":"A · ")}{a.name}</strong>
          {a.key && <DownloadLink project={project} asset={a} label="下载原件"/>}
          {use && <button onClick={()=>use(a)}><Check/>选用</button>}
        </div>
        <p>{[origins[a.origin],a.size || a.ratio,a.duration && a.duration.toFixed(1)+" 秒",a.model].filter(Boolean).join(" · ")}</p>
        {a.prompt && <p className="fc-caption">{a.prompt}</p>}
      </div>)}
    </div>
  </Modal>
}

export function RemoveDialog({nodes, downstream, close, remove}: {
  nodes: Card[]; downstream: Card[]; close: () => void; remove: () => void
}) {
  return <Modal title={"移出 "+nodes.length+" 个节点？"} close={close}>
    <p>{downstream.length>0 && "将断开与「"+downstream.map(n=>n.title).join("、")+"」的输入连线。"}
      已有结果和源文件保留在素材历史里，可以撤销这次操作。</p>
    <div className="fc-actions"><button onClick={close}>取消</button>
      <button className="fc-danger" onClick={remove}>移出画布</button></div>
  </Modal>
}

export function FileDialog({asset,project,close,done}: {
  asset:Asset;project:string;close:()=>void;done:(name:string)=>void
}) {
  const path="/projects/"+project
  const current=useQuery({queryKey:["canvas-project",project],queryFn:()=>call<Project>(path),gcTime:0,staleTime:0})
  const [kind,setKind]=useState<CardData["kind"]>("role")
  const [name,setName]=useState(asset.name.replace(/\.[a-z0-9]{2,5}$/i,"").slice(0,70))
  const [look,setLook]=useState("")
  const [issue,setIssue]=useState("")
  const [saving,save]=useState(false)
  const character=current.data?.assets?.find(c=>kind==="role" && c.kind===kind && c.name===name.trim())
  async function submit() {
    if(!current.data||saving)return
    save(true)
    try{
      await call(path+"/assets",{revision:current.data.revision,card:{kind,name:name.trim(),locked:false,
        look:kind==="role"?look.trim():"",match_mode:kind==="style"?"fixed":"auto",
        references:[{key:asset.key,view:"基准图"}]}})
      done(name.trim())
    }catch(e){setIssue(errorMessage(e));void current.refetch()}
    finally{save(false)}
  }
  return <Modal title="存入项目素材库" close={()=>{if(!saving)close()}}>
    <div className="fc-file">
      <div className="fc-stage"><Media asset={asset} project={project}/></div>
      <div className="fc-tabs">{Object.entries(assetKinds).map(([key,label])=>
        <button aria-pressed={kind===key} key={key} onClick={()=>setKind(key as CardData["kind"])}>{label}</button>)}</div>
      <label>素材名称<input maxLength={70} aria-label="素材名称" value={name} onChange={e=>setName(e.target.value)}/></label>
      {kind==="role" && <label>造型<input maxLength={200} aria-label="造型" value={look} onChange={e=>setLook(e.target.value)} placeholder="可选，如雨衣、夜戏"/></label>}
    </div>
    {character && <p>沿用已有角色「{character.name}」的身份，新建一套造型。</p>}
    <p>把当前图片作为新素材卡的基准图。保存为未锁定草稿，确认并锁定后才参与正式镜头匹配。</p>
    {current.data?.auto_delivery?.enabled && <p className="fc-warning">项目有自动交付授权，请先在导演工作台核对后再添加。</p>}
    {(issue||current.error) && <p className="fc-warning">{issue||current.error?.message}</p>}
    <div className="fc-actions"><button disabled={saving} onClick={close}>取消</button>
      <button className="fc-primary" onClick={submit} disabled={!name.trim()||saving||current.isFetching||!current.data||current.data.auto_delivery?.enabled}>保存素材草稿</button></div>
  </Modal>
}

export function GroupDialog({name, close, save, template, graph, selection}: {
  name: string; close: () => void; save: (name: string)=>void; template:boolean;graph:Graph;selection:string[]
}) {
  const [title,setTitle] = useState(name)
  const external=graph.edges.filter(e=>selection.includes(e.target)&&!selection.includes(e.source)).length
  const limit=graph.templates.length>=30 || graph.templates.reduce((n,t)=>n+t.nodes.length,selection.length)>500
  const issue=!template?"":limit?"每个项目最多保存 30 个模板，合计 500 个节点":
    graph.templates.some(t=>t.title===title.trim())?"已存在同名模板，请换一个名称":""
  return <Modal title={template?"存为工作流模板":"节点分组"} close={close}>
    <input aria-label={template?"模板名称":"分组名称"} maxLength={80} value={title} onChange={e=>setTitle(e.target.value)}
      onFocus={e=>e.target.select()} onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&title.trim()&&!issue)save(title.trim())}}/>
    {template && <p className="fc-hint">保存所选 {selection.length} 个节点的布局、内部连线、文字和参数。使用时生成独立副本，原片、历史和授权不会带入。
      {external>0 && " 有 "+external+" 条外部输入需要重新连接。"}</p>}
    {issue && <p className="fc-warning">{issue}</p>}
    <div className="fc-actions"><button onClick={close}>取消</button>
      <button className="fc-primary" disabled={!title.trim()||!!issue} onClick={()=>save(title.trim())}>{template?"保存模板":"保存分组"}</button></div>
  </Modal>
}

export function MissingToolDialog({card,asset,close,reuse}: {
  card:Card; asset?:Asset; close:()=>void; reuse:(a:Asset)=>void
}) {
  return <Modal title="只读节点" close={close}>
    <strong>{card.title}</strong>
    <p>本机缺少工具 {card.tool} v{card.tool_version}。恢复对应版本后可以继续编辑。原有参数、输入连线和历史版本已保留。</p>
    {card.prompt && <p className="fc-caption">{card.prompt}</p>}
    {Object.keys(card.params).length>0 && <details className="fc-pricing"><summary>查看原参数</summary>
      <pre className="whitespace-pre-wrap">{JSON.stringify(card.params,null,2)}</pre></details>}
    <div className="fc-actions"><button onClick={close}>返回画布</button>
      {asset && <button className="fc-primary" onClick={()=>reuse(asset)}>作为普通{labels[asset.kind]}放入画布</button>}
    </div>
  </Modal>
}

export function Help({close}: {close: () => void}) {
  return <Modal title="画布操作" close={close}>
    <p><Sparkles/> 选中一张图，点「提案」尝试不同运镜。可以编辑、删减分支，应用后一次撤销。点分组标题旁的箭头可折叠分组。</p>
    <div className="fc-keys">
      {[["添加节点","双击空白 / 右键"],["平移画布","空格 + 拖动 / 中键"],["缩放","滚轮 / 双指"],
        ["框选节点","选择模式拖动"],["复制分支","Ctrl + D"],["撤销 / 重做","Ctrl + Z / Ctrl + Shift + Z"],
        ["移出选中项","Delete"],["粘贴图文","Ctrl + V"],["保存","Ctrl + S"],["退出选择","Esc"]].map(([action,key])=>
          <div key={action}><span>{action}</span><kbd>{key}</kbd></div>)}
    </div>
    <p><Film/> 连线只引用素材。预览生成会列出本次输入，真实调用需要另行确认。</p>
  </Modal>
}
