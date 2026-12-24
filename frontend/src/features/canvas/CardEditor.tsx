import { Suspense, useLayoutEffect, useRef, useState } from "react"
import { useViewport, useViewportStore } from "@xyflow/react"
import { ArrowDown, ArrowUp, ChevronRight, CircleAlert, Dices, ImagePlus, MoveUpRight, Sparkles, X } from "lucide-react"
import type { Catalog, Resolution } from "../studio/client"
import { Media } from "./CanvasCard"
import { browserEditor } from "./toolEditors"
import {
  cardHeight, cardWidth, labels, modes, type Asset, type Card, type Frame, type InputMode, type Ratio,
  type Tool, type Wire,
} from "./model"

type Props = {
  frame: Frame; project: string; catalog: Catalog; node: Card; tool: Tool; assets: Map<string, Asset>
  edit: (change: Partial<Card>, merge?: string) => void
  wires: (edges: Wire[]) => void
  locate: (key: string) => void; chooseInput: () => void
  preview: () => void; busy: boolean
}

const ratios: Ratio[] = ["16:9", "9:16", "1:1"]

function TargetPicker({node,tool,edit}: Pick<Props,"node"|"tool"|"edit">) {
  const preset=String(node.params.preset || "")
  const options=tool.targets || []
  const target=options.find(t=>t.id===preset)
  if(!options.length && !preset && !tool.target_issue)return null
  const seed=(value:number)=>{
    if(Number.isInteger(value) && value>=0 && value<=4294967295)
      edit({params:{...node.params,seed:value}},"seed:"+node.id)
  }
  return <>
    <div className="fc-targets">
      <select aria-label="执行方式" value={preset} onChange={e=>edit({params:{...node.params,preset:e.target.value}})}>
        <option value="">默认 · 模拟或云模型</option>
        {preset && !target && <option value={preset} disabled>缺少模板 · {preset}</option>}
        {options.map(t=><option key={t.id} value={t.id}>本机 ComfyUI · {t.name}</option>)}
      </select>
      {target && <>
        <label>种子<input type="number" aria-label="随机种子" min={0} max={4294967295} value={node.params.seed}
          onChange={e=>seed(e.target.valueAsNumber)}/></label>
        <button aria-label="换一个种子" title="换一个种子" onClick={()=>seed(crypto.getRandomValues(new Uint32Array(1))[0])}><Dices/></button>
      </>}
    </div>
    {target && <small className="fc-target-info">{target.needs_image?"需要 1 张原图":"仅文字"} · {target.steps} 步
      {target.frames && " · "+target.frames+" 帧 · "+target.fps+" fps"}</small>}
    {(tool.target_issue || (preset && !target)) && <small className="fc-warning">{tool.target_issue || "本机模板未启用，请检查后端配置"}</small>}
  </>
}

function VideoOptions({node, catalog, edit}: Pick<Props, "node" | "catalog" | "edit">) {
  const videos = catalog.video
  const choice = node.video_choice
  const model = videos?.models.find(m => m.id === (choice?.model || videos.default_model))
  const change = (value: string) => {
    const match = videos?.models.find(m => m.id === value)
    edit({video_choice: match ? {model: value, resolution: match.recommended} : null})
  }
  return <>
    {videos && <>
      <select aria-label="视频模型" value={choice?.model ?? ""} onChange={e => change(e.target.value)}>
        <option value="">默认 · {videos.models.find(m => m.id === videos.default_model)?.label || "自定义"}</option>
        {videos.models.map(m => <option value={m.id} key={m.id}>Seedance 2.0 {m.label}</option>)}
      </select>
      <select aria-label="清晰度" value={choice?.resolution || videos.default_resolution}
        onChange={e => edit({video_choice: {model: choice?.model || "", resolution: e.target.value as Resolution}})}>
        {(model?.resolutions || videos.default_resolutions).map(size => <option key={size}>{size}</option>)}
      </select>
    </>}
    <select aria-label="视频时长" value={node.duration} onChange={e => edit({duration: +e.target.value})}>
      {Array.from({length: 12}, (_, i) => i+4).map(n => <option value={n} key={n}>{n} 秒</option>)}
    </select>
    <select aria-label="图片输入模式" value={node.mode} onChange={e=>edit({mode:e.target.value as InputMode})}>
      {Object.entries(modes).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
    </select>
  </>
}

// Keep controls at readable screen size while the node and its connections zoom.
export function CardEditor({frame, project, node, catalog, tool, assets, edit, wires, locate, chooseInput, preview, busy}: Props) {
  const viewport = useViewport()
  const width = useViewportStore(s => s.width)
  const height = useViewportStore(s => s.height)
  const host = useRef<HTMLElement>(null)
  const [measured, setMeasured] = useState(180)
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setMeasured(entry.target.getBoundingClientRect().height))
    if (host.current) observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  const position = frame.layout.positions[node.id]
  const cx = (position.x + cardWidth / 2) * viewport.zoom + viewport.x
  const top = position.y * viewport.zoom + viewport.y
  const bottom = top + cardHeight * viewport.zoom
  const half = Math.min(460, width - 24) / 2
  // Prefer the space below this card, then move aside if it would cover another branch.
  const side = cardWidth * viewport.zoom / 2 + 25 + half
  const candidates = [
    [cx,bottom+14], [cx,top-measured-55], [cx+side,top+18], [cx-side,top+18],
    [cx+half,bottom+14],[cx-half,bottom+14],[cx+half,top-measured-55],[cx-half,top-measured-55],
  ]
  const {x,y} = candidates.map(([u,v],i)=>{
    const x = Math.max(12 + half, Math.min(u, width - half - 12))
    const y = Math.max(76,Math.min(v,height-measured-8))
    let score = i*100 + Math.abs(u-x) + Math.abs(v-y)
    for (const [id,p] of Object.entries(frame.layout.positions)) {
      const l = p.x*viewport.zoom+viewport.x, t = p.y*viewport.zoom+viewport.y
      const w = Math.min(x+half,l+cardWidth*viewport.zoom+8)-Math.max(x-half,l-8)
      const h = Math.min(y+measured,t+cardHeight*viewport.zoom+4)-Math.max(y,t-(id===node.id?48:8))
      if (w>0 && h>0) score += w*h*(id===node.id?10:1)
    }
    return {x,y,score}
  }).sort((a,b)=>a.score-b.score)[0]
  if (width > 660 && (cx < -160 || cx > width + 160 || bottom < 0 || top > height)) return null
  const {nodes, edges} = frame.document
  const inputs = edges.filter(e => e.target === node.id)
  const local = tool.executor !== "media"
  const onDevice = !local && !!node.params.preset
  const unavailable = onDevice && !tool.targets?.some(t=>t.id===node.params.preset)
  const render = browserEditor(tool)
  const Inspector = render?.Inspector
  const linkedTitle=render?.textLabel && inputs.length ? nodes.find(n=>n.id===inputs[0].source)?.prompt : undefined

  const reorder = (input: Wire, delta: number) => {
    const next = [...edges]
    const a = edges.indexOf(input), b = edges.indexOf(inputs[inputs.indexOf(input) + delta])
    if (a < 0 || b < 0) return
    ;[next[a], next[b]] = [next[b], next[a]]
    wires(next)
  }
  let pictureIndex = 0
  return <section ref={host} aria-label={node.title + " 编辑器"} className="fc-editor nodrag nopan nowheel"
    style={{left: x, top: Math.max(y, 68)}} onPointerDown={e => e.stopPropagation()}>
    {Object.keys(tool.inputs).length>0 && <div className="fc-inputs">
      {inputs.map((edge,i)=>{
        const from = nodes.find(n=>n.id===edge.source)!
        const asset = edge.asset_id ? assets.get(edge.asset_id) : null
        const missing = from.kind==="text" ? !from.prompt.trim() : !asset
        const canUpdate = from.asset_id && from.asset_id !== asset?.id
        const role = !onDevice && from.kind === "image" && node.tool === "video" && node.mode !== "reference_image"
          ? ["首帧","尾帧"][pictureIndex++] : ""
        return <div key={from.id} className={"fc-input"+(missing?" missing":"")}>
          <button title="定位输入" onClick={()=>locate(from.id)}>
            {asset?.key ? <Media key={asset.id} asset={asset} project={project}/> : missing ? <CircleAlert/> : null}
            <span>{role || labels[from.kind]} · {from.title}{missing ? " 待输入" : ""}</span><MoveUpRight/>
          </button>
          {canUpdate && <button className="fc-update" onClick={()=>wires(edges.map(e=>e===edge ? {...e,asset_id:from.asset_id}:e))}>
            更新引用</button>}
          {i>0 && <button title="输入前移" onClick={()=>reorder(edge,-1)}><ArrowUp/></button>}
          {i<inputs.length-1 && <button title="输入后移" onClick={()=>reorder(edge,1)}><ArrowDown/></button>}
          <button title={"断开 "+from.title} onClick={()=>wires(edges.filter(e=>e!==edge))}><X/></button>
        </div>
      })}
      <button className="fc-add-input" onClick={chooseInput}><ImagePlus size={14}/>{inputs.length ? "连接" : "添加输入"}</button>
    </div>}
    {Inspector ? <Suspense fallback={<small>正在加载编辑器…</small>}>
      <Inspector node={node} tool={tool} edit={edit} linkedText={linkedTitle}/>
    </Suspense> : local ? <div className="fc-params">
      {render?.textLabel && <label>{render.textLabel}
        <input aria-label={render.textLabel} disabled={linkedTitle!=null} value={linkedTitle ?? node.prompt}
          placeholder="写下片名，或接入文本" maxLength={32}
          onChange={e=>edit({prompt:e.target.value},"title:"+node.id)} />
      </label>}
      {Object.entries(tool.parameters).map(([key, field]) =>
        <label key={key}>{field.title}
          {field.enum ? <select aria-label={field.title} value={node.params[key]}
            onChange={e=>edit({params:{...node.params,[key]:e.target.value}})}>
            {field.enum.map(v=><option key={v}>{v}</option>)}
          </select> : field.type==="string" ? <input type="text" aria-label={field.title} maxLength={field.maxLength}
            value={node.params[key]} placeholder="可选" onChange={e=>edit({params:{...node.params,[key]:e.target.value}}, "param:"+node.id+key)}/> :
          <input type="number" min={field.minimum} max={field.exclusiveMaximum == null ? field.maximum : field.exclusiveMaximum - .001}
            step="0.01" value={node.params[key]} onChange={e=>{
              const value = e.target.valueAsNumber
              if (Number.isFinite(value) && value >= (field.minimum ?? -Infinity) && value <= (field.maximum ?? Infinity)
                  && value < (field.exclusiveMaximum ?? Infinity))
                edit({params: {...node.params, [key]:value}}, "param:"+node.id+key)
            }}/>}
        </label>)}
    </div> : <textarea aria-label={node.title+" 提示词"} value={node.prompt} maxLength={6000}
      placeholder={node.kind==="video" ? "描述动作、运镜和节奏…" : "描述想要的画面、光线和风格…"}
      onChange={e=>edit({prompt:e.target.value}, "prompt:"+node.id)}
      onKeyDown={e=>{if ((e.ctrlKey||e.metaKey) && e.key==="Enter" && !busy && !unavailable) preview()}}/>}
    {!local && <TargetPicker node={node} tool={tool} edit={edit}/>}
    {(!local || render) && <div className="fc-options">
      {node.tool === "video" && !onDevice && <VideoOptions node={node} catalog={catalog} edit={edit}/>}
      <select aria-label="画幅" value={node.ratio} onChange={e=>edit({ratio:e.target.value as Ratio})}>
        {ratios.map(r=><option key={r}>{r}</option>)}
      </select>
      {render && <small>{render.summary}</small>}
    </div>}
    <div className="fc-editor-footer"><small>{tool.unavailable || (busy ? "项目任务进行中" : onDevice ? "项目服务器 · 本机 GPU" : local ? "本地处理 · 无模型调用" : "默认模拟 · 确认后运行")}</small>
      <button className="fc-primary" disabled={busy || !!tool.unavailable || unavailable} onClick={preview}>
        <Sparkles size={14}/>{render?.inspect || (local ? "预览处理" : onDevice ? "预览本机任务" : "预览生成")}<ChevronRight size={14}/>
      </button>
    </div>
  </section>
}
