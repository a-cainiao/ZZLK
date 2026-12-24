import { memo, useId, useState } from "react"
import { Handle, Position, type Node, type NodeProps } from "@xyflow/react"
import {
  ArrowUpRight, Check, Copy, Download, Film, History,
  ImagePlus, Layers2, Library, LoaderCircle, LockKeyhole, Maximize2, Plus, Scissors, Trash2, Upload, WandSparkles,
} from "lucide-react"
import { assetName, assetUrl, type Asset, type Card, type Kind, type Run, type Tool } from "./model"
import { toolIcon } from "./toolEditors"

export { cardIcons } from "./toolEditors"
export type Action = "duplicate" | "delete" | "versions" | "upload" | "open" | "branch" | "edit" | "cut" | "file" | "propose" | "details"
type Data = {
  item: Card; tool: Tool; project: string; asset?: Asset; poster?: Asset; version: number; total: number
  run?: Run; selectedAlone: boolean; needsInput: boolean; newer: boolean; canBranch: boolean
  act: (action: Action, id: string) => void
  edit: (id: string, change: Partial<Card>, merge?: string) => void
}
export type FlowCard = Node<Data, "creative">

// Original artwork for the empty canvas and local placeholders. It is never
// submitted to a model or exposed as a generated or downloadable asset.
export function Landscape({ dusk = false }: {dusk?: boolean}) {
  const uid = useId().replace(/:/g, "")
  const paint = (name: string) => "url(#" + uid + name + ")"
  return <svg aria-hidden="true" viewBox="0 0 300 180" preserveAspectRatio="xMidYMid slice" className="fc-landscape">
    <defs>
      <linearGradient id={uid+"sky"} x2="0" y2="1">
        <stop stopColor={dusk ? "#322978" : "#4551a0"} />
        <stop offset=".33" stopColor={dusk ? "#8764c4" : "#9999e6"} />
        <stop offset=".65" stopColor={dusk ? "#ffc0a0" : "#fbcaba"} />
        <stop offset="1" stopColor="#dca3de"/>
      </linearGradient>
      <linearGradient id={uid+"land"} x2=".2" y2="1">
        <stop stopColor="#4a4789" /><stop offset=".99" stopColor="#171941" />
      </linearGradient>
      <linearGradient id={uid+"water"} x2=".4" y2="1">
        <stop stopColor="#f8c6be"/><stop offset="1" stopColor="#6556ad" />
      </linearGradient>
      <radialGradient id={uid+"glow"}>
        <stop stopColor="#fff5c6" stopOpacity=".88" /><stop offset="1" stopColor="#ffb0b5" stopOpacity="0"/>
      </radialGradient>
    </defs>
    <path fill={paint("sky")} d="M0 0H300V180H0z" />
    <circle cx="197" cy="78" r="88" fill={paint("glow")}/>
    <circle cx="197" cy="78" r="26" fill="#fff1d3"/>
    <g fill="#fce5e7" opacity=".65">
      <path d="M0 54Q40 43 87 48L36 49 111 54Z M224 36L282 32 245 36 300 37Z M130 78L169 76 191 79Z" />
      <path d="M114 21l1-5 1 5 5 1-5 1-1 5-1-5-5-1Z M244 58l1-3 1 3 3 1-3 1-1 3-1-3-3-1Z"/>
    </g>
    <path fill="#9380bb" d="M0 76L45 83 79 75 135 100 159 92 182 108 223 83 237 85 279 57 300 67V136H0z" />
    <path fill="#7764a4" d="M0 60L34 74 67 101 83 95 152 123 187 109 209 116 258 92 277 94 300 77V144H0z"/>
    <path fill={paint("water")} d="M0 118H300V180H0Z"/>
    <path fill="#ffdcc9" opacity=".86" d="M153 120L230 121 180 124 223 126 173 127 202 130 158 132 191 128 144 125 182 123Z M181 135l20-1 13 2Z"/>
    <path fill={paint("land")} d="M0 66Q57 123 108 115L178 135 85 145 0 166Z M300 89L265 106 213 116 266 119 300 130Z"/>
    <path fill="#222042" d="M0 130L34 121 108 141 152 158 247 174 300 166V180H0Z M300 117L276 135 212 151 300 151Z"/>
    {[10,21,38,49,233,267,275,291,298].map((x,i)=><path key={x} transform={"translate("+x+" "+(x<50?134:148)+") scale("+[1.6,1,1.2,.65,.58,.73,1.2,1.8,1.25][i]+")"} fill="#222042"
      d="M0 -43L-6 -21 -3 -23 -10 -7 -6 -11 -11 2 12 2 7 -9 10 -7 3 -24 7 -19Z"/>)}
    <path d="M75 66q5 -1 8 3 2 -6 8 -6 M100 59q3 0 5 2 1 -4 5 -4" fill="none" stroke="#393161" strokeWidth="1.5"/>
  </svg>
}

export function Media({asset, project, poster, controls = false}: {
  asset: Asset; project: string; poster?: Asset; controls?: boolean
}) {
  const [failed, setFailed] = useState(false)
  if (failed) return <span className="fc-fallback">预览不可用，请检查原件或下载查看</span>
  if (asset.origin === "mock") return <div className="fc-placeholder">
    {poster?.key ? <img src={assetUrl(project, poster)} alt="输入参考图" /> : <Landscape dusk={asset.kind === "video"}/>}
    <span><Layers2 size={13}/>模拟占位</span>
  </div>
  if (asset.kind === "image") return <img src={assetUrl(project, asset)} alt={asset.name}
    loading="lazy" draggable={false} onError={() => setFailed(true)}/>
  return <video key={asset.id} className={controls ? "nodrag nopan" : ""} preload="metadata" playsInline
    controls={controls} src={assetUrl(project, asset)} onError={() => setFailed(true)}/>
}

export function DownloadLink({project, asset, label}: {project: string; asset: Asset; label?: string}) {
  return <a href={assetUrl(project, asset)} download={assetName(asset)} aria-label={"下载 " + asset.name} title="下载原件">
    <Download size={15} />{label}</a>
}

function SourcePort({branch}: {branch: () => void}) {
  return <Handle type="source" position={Position.Right} className="fc-port fc-source" aria-label="拉出分支"
    role="button" tabIndex={0} onClick={e => {e.stopPropagation(); branch()}}
    onKeyDown={e => {if (e.key === "Enter" || e.key === " ") {e.preventDefault(); e.stopPropagation(); branch()}}}>
    <Plus size={14} />
  </Handle>
}

const Pending = ({kind}: {kind: Kind}) => {
  const Icon = kind === "image" ? ImagePlus : Film
  return <><Icon strokeWidth={1.4} size={29}/><span>{kind === "image" ? "描述画面，或上传图片" : "连接首帧，或上传视频"}</span></>
}

function CreativeCard({data, selected}: NodeProps<FlowCard>) {
  const {item: n, asset, version, total, poster, project, run, act, edit} = data
  const busy = run?.status === "running", failed = run?.status === "failed"
  const local = data.tool.executor !== "media" && n.kind !== "text"
  const locked = data.tool.readonly
  const Icon = toolIcon(data.tool)
  const [naming, rename] = useState(false)
  const action = (name: Action) => () => act(name, n.id)
  return <article className={"fc-node fc-" + n.kind + (selected ? " selected" : "")} aria-label={n.title}>
    <div className="fc-node-heading">
      <Icon size={15}/>
      {naming ? <input className="nodrag nopan" aria-label="节点名称" maxLength={80} defaultValue={n.title} autoFocus
        onFocus={e => e.currentTarget.select()}
        onBlur={e => {if (e.target.value.trim()) edit(n.id, {title:e.target.value.trim()}); rename(false)}}
        onKeyDown={e=>{if(e.key==="Enter")e.currentTarget.blur()
          if(e.key==="Escape"){e.currentTarget.value=n.title; e.currentTarget.blur()}}}/>
      : <span title={locked ? n.title : "双击重命名"} onDoubleClick={e=>{e.stopPropagation();if (!locked) rename(true)}}>{n.title}</span>}
      {locked ? <button className="nodrag fc-readonly" title={data.tool.unavailable} onClick={action("details")}>
        <LockKeyhole size={12}/>只读</button>
        : busy ? <span className="fc-running"><LoaderCircle size={13} className="animate-spin"/>生成中</span>
        : failed ? <span className="fc-failed" title={run.detail}>生成失败</span>
        : data.needsInput ? <small>待输入</small> : data.newer ? <small>输入有新版</small> : null}
      {total > 0 && <button className="nodrag" onClick={e=>{e.stopPropagation();act("versions",n.id)}} title="历史版本" aria-label={n.title + " 历史版本"}>
        <History size={12}/> {version ? "v"+version : total+" 个版本"}</button>}
    </div>
    <div className="fc-node-body">
      {n.kind === "text" ?
        <textarea className="nodrag nopan nowheel" readOnly={locked} value={n.prompt} aria-label={n.title+" 内容"} maxLength={6000}
          onFocus={action("edit")} onChange={e=>edit(n.id,{prompt:e.target.value},"text:"+n.id)}
          placeholder="写下创意、对白或画面描述…" />
      : asset ? <div className="fc-node-output" onDoubleClick={e=>{e.stopPropagation();act("open",n.id)}}>
          <Media key={asset.id} project={project} asset={asset} poster={poster} controls={selected}/>
          {asset.kind === "video" && !selected && asset.duration!=null && <span className="fc-duration">{asset.duration.toFixed(1)}s</span>}
        </div>
      : local ? <div className="fc-card-empty"><Icon strokeWidth={1.4} size={29}/>{data.tool.description}</div>
      : poster?.key && n.kind==="video" ? <div className="fc-node-output fc-poster">
          <Media key={poster.id} asset={poster} project={project}/>
          <span><Film size={14}/>{n.mode==="reference_image"?"参考图":"首帧"}预览 · 待生成</span>
        </div>
      : <div className="fc-card-empty"><Pending kind={n.kind}/>
          <button className="nodrag" onClick={action("upload")}><Upload size={13}/>上传{n.kind==="image"?"图片":"视频"}</button>
        </div>}
      {busy && <div className="fc-card-busy"><LoaderCircle className="animate-spin" />{run.target ? "本机模型处理中" : local ? "正在处理" : run.real ? "正在生成" : "正在生成模拟结果"}</div>}
      {Object.keys(data.tool.inputs).length > 0 && <Handle type="target" isConnectableStart={false} isConnectableEnd={!locked} position={Position.Left} className="fc-port fc-target" />}
      {data.canBranch && <SourcePort branch={action("branch")}/>}
    </div>
    <div className="fc-node-tools nodrag nopan" onClick={e => e.stopPropagation()}>
      {asset && <button title="放大查看" onClick={action("open")}><Maximize2/></button>}
      {asset?.key && <DownloadLink project={project} asset={asset}/>}
      {asset?.key && asset.kind==="image" && <button title="存入素材库" onClick={action("file")}><Library/></button>}
      {asset?.key && asset.kind==="video" && <button title="加入剪辑" onClick={action("cut")}><Scissors/></button>}
      {data.tool.executor === "media" && <button title="上传新版本" onClick={action("upload")}><Upload/></button>}
      {data.selectedAlone && <button title="导演提案" aria-label={"为 "+n.title+" 创建提案"} onClick={action("propose")}><WandSparkles/></button>}
      {data.canBranch && <button title="派生节点" onClick={action("branch")}><ArrowUpRight/></button>}
      {!locked && <>
        <button title="复制分支" aria-label={"复制分支 "+n.title} onClick={action("duplicate")}><Copy/></button>
        <button title="移除节点" aria-label={"移除 "+n.title} onClick={action("delete")}><Trash2/></button>
      </>}
    </div>
    {data.selectedAlone && n.kind==="text" && <div className="fc-text-foot">
      <span>{n.prompt.length} / 6000</span><span><Check size={12}/>文本输入</span></div>}
  </article>
}

export const nodeTypes = { creative: memo(CreativeCard) }
