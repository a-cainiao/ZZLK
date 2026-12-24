import { useEffect, useRef, useState } from "react"
import { Aperture, Box, Grid3X3, Move3D, Orbit, RotateCcw, Sun } from "lucide-react"
import { Modal } from "./Modal"
import { errorMessage, type Card, type Preview, type Ratio, type RunRequest } from "./model"
import type { InspectorProps } from "./toolEditors"
import { createStage } from "./stageRenderer"
import "./stage.css"

type Params=Card["params"]
const sizes: Record<Ratio, [number,number]> = {"16:9":[960,540],"9:16":[540,960],"1:1":[744,744]}
const clamp=(value:number,low:number,high:number)=>Math.min(high,Math.max(low,value))
const lenses=[
  {name:"全景",distance:7.5,focal:32,pitch:12,aim_y:1.05},
  {name:"中景",distance:5.5,focal:38,pitch:9,aim_y:1.05},
  {name:"近景",distance:3.25,focal:65,pitch:3,aim_y:1.44},
]

function Viewfinder({params,ratio,guides=false,change}: {
  params:Params;ratio:Ratio;guides?:boolean;change?:(p:Params)=>void
}) {
  const host=useRef<HTMLDivElement>(null)
  const stage=useRef<ReturnType<typeof createStage> | null>(null)
  const drag=useRef<{x:number;y:number;azimuth:number;pitch:number}|null>(null)
  const [error,setError]=useState("")
  useEffect(()=>{
    if(!host.current)return
    const el=host.current
    try{
      const view=createStage(...sizes[ratio])
      stage.current=view
      el.replaceChildren(view.canvas)
      view.canvas.setAttribute("aria-label","3D 机位画面")
      return ()=>{
        view.dispose()
        stage.current=null
        el.replaceChildren()
      }
    }catch(e){setError(errorMessage(e))}
  },[ratio])
  useEffect(()=>{
    if(stage.current)stage.current.render(params,guides)
  },[ratio,params,guides])
  if(error) return <p role="alert" className="fc-warning">{error}</p>
  return <div className={"fc-viewfinder"+(change?" interactive":"")+(guides?" guides":"")}
    onPointerDown={e=>{
      if(!change)return
      drag.current={x:e.clientX,y:e.clientY,azimuth:+params.azimuth,pitch:+params.pitch}
      e.currentTarget.setPointerCapture(e.pointerId)
    }}
    onPointerMove={e=>{
      const d=drag.current
      if (!d||!change)return
      change({
        azimuth:clamp(Math.round(d.azimuth+(d.x-e.clientX)*.35),-180,180),
        pitch:clamp(Math.round(d.pitch+(e.clientY-d.y)*.25),-15,80),
      })
    }}
    onLostPointerCapture={()=>{drag.current=null}}>
    <div ref={host}/>
  </div>
}

function StageDialog({node,tool,edit,close}:InspectorProps&{close:()=>void}) {
  const [p,set]=useState(node.params)
  const [ratio,crop]=useState(node.ratio)
  const [guides,guide]=useState(true)
  const [tab,setTab]=useState("机位")
  const update=(patch:Params)=>set(current=>({...current,...patch}))
  const defaults=()=>set(Object.fromEntries(Object.entries(tool.parameters).map(([k,v])=>[k,v.default])))
  function slider(k:string,unit:string,step=1) {
    const field=tool.parameters[k]
    return <label key={k} className="fc-stage-range">
      <span>{field.title}<output>{p[k]}{unit}</output></span>
      <input aria-label={field.title} type="range" step={step} min={field.minimum} max={field.maximum}
        value={p[k]} onChange={e=>update({[k]:e.target.valueAsNumber})}/>
    </label>
  }
  const setup=(name:string)=>update({setup:name,a_x:name==="双人对话"?-.85:0,a_z:name==="双人对话" ? .15 : 0,
    a_turn:name==="双人对话"?65:15,aim_x:0})
  const tabs=[["机位",Aperture],["站位",Move3D],["灯光",Sun]] as const
  return <Modal title="3D Box · 布景与机位" close={close} wide>
    <div className="fc-stage-layout">
      <div className="fc-stage-monitor">
        <div className="fc-stage-header">
          <span><Orbit/> 拖动画面环绕取景</span>
          <select aria-label="机位画幅" value={ratio} onChange={e=>crop(e.target.value as Ratio)}>
            {Object.keys(sizes).map(r=><option key={r}>{r}</option>)}
          </select>
          <button aria-pressed={guides} onClick={()=>guide(!guides)}><Grid3X3/> 辅助线</button>
        </div>
        <div className="fc-stage-bg"><Viewfinder params={p} ratio={ratio} change={update} guides={guides}/></div>
        <div className="fc-stage-strip"><span>{p.focal} mm</span><span>{p.distance} m</span>
          <span>{p.azimuth}° / {p.pitch}°</span><span>{p.light}</span></div>
      </div>
      <section className="fc-stage-settings">
        <div className="fc-tabs">{tabs.map(([name,Icon])=>
          <button key={name} aria-pressed={tab===name} onClick={()=>setTab(name)}><Icon/>{name}</button>)}</div>
        {tab==="机位" && <>
          <div className="fc-stage-choices">{lenses.map(({name,...rest})=>
            <button key={name} onClick={()=>update({...rest,aim_x:name==="近景"?p.a_x:0})}>{name}</button>)}</div>
          {slider("focal"," mm")}{slider("distance"," m",.05)}
          {slider("azimuth","°")}{slider("pitch","°")}
          {slider("aim_x"," m",.05)}{slider("aim_y"," m",.05)}
        </>}
        {tab==="站位" && <>
          <div className="fc-stage-choices">{tool.parameters.setup.enum!.map(s=>
            <button key={s} aria-pressed={p.setup===s} onClick={()=>setup(s)}>{s}</button>)}</div>
          {slider("a_x"," m",.05)}{slider("a_z"," m",.05)}{slider("a_turn","°")}
          {p.setup==="双人对话" && <>{slider("b_x"," m",.05)}{slider("b_z"," m",.05)}{slider("b_turn","°")}</>}
        </>}
        {tab==="灯光" && <>
          <div className="fc-stage-choices">{tool.parameters.light.enum!.map(s=>
            <button key={s} aria-pressed={p.light===s} onClick={()=>update({light:s})}>{s}</button>)}</div>
          {slider("key_light","°")}
          <p>调整主光的水平角度，观察明暗关系和投影。变换机位时，光源保持在同一位置。</p>
        </>}
      </section>
    </div>
    <div className="fc-actions fc-stage-save">
      <button onClick={defaults}><RotateCcw/>重置布景</button>
      <small>辅助线不会写入参考图</small>
      <button onClick={close}>取消</button>
      <button className="fc-primary" onClick={()=>{edit({params:p,ratio});close()}}>应用机位</button>
    </div>
  </Modal>
}

export function StageEditor(props:InspectorProps) {
  const [open,setOpen]=useState(false)
  const p=props.node.params
  return <div className="fc-stage-entry">
    <button onClick={()=>setOpen(true)}><Box/>编辑 3D 布景</button>
    <small>{p.setup} · {p.focal} mm · {p.light}</small>
    {open && <StageDialog {...props} close={()=>setOpen(false)}/>}
  </div>
}

export function StagePreview({quote}:{quote:Preview}) {
  return <div className="fc-stage-bg"><Viewfinder params={quote.params} ratio={quote.ratio}/></div>
}

export async function stageFrame(quote:Preview,request:RunRequest,progress:(n:number)=>void,signal:AbortSignal) {
  signal.throwIfAborted()
  const [w,h]=quote.resolution.split("×").map(Number)
  const stage=createStage(w,h)
  try {
    stage.render(quote.params)
    const blob=await new Promise<Blob|null>(resolve=>stage.canvas.toBlob(resolve,"image/jpeg",.95))
    signal.throwIfAborted()
    if(!blob) throw new Error("未能生成参考图，请检查浏览器的图形加速设置")
    const body=new FormData()
    body.set("request",JSON.stringify(request))
    body.append("frame",blob,"shot.jpg")
    progress(1)
    return body
  } finally {stage.dispose()}
}
