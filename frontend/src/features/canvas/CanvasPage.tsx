import { useEffect, useRef, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { ReactFlowProvider } from "@xyflow/react"
import { useNavigate, useParams } from "react-router-dom"
import { Clapperboard, LoaderCircle } from "lucide-react"
import { call, type Catalog } from "../studio/client"
import { canvasPath, errorMessage, type Recent, type Snapshot, type Tool, type Tools } from "./model"
import { Workspace } from "./Workspace"
import { browserEditor } from "./toolEditors"
import "@xyflow/react/dist/style.css"
import "./canvas.css"

function Loading({error, home=false}: {error?:string;home?:boolean}) {
  return <main className="fc-loading fc-ui"><Clapperboard/><strong>映作 · 自由画布</strong>
    {error ? <><p>{error}</p><button onClick={()=>location.reload()}>重新连接</button>
      {home && <a href="/canvas">返回画布</a>}<a href="/studio">打开导演工作台</a></> : <LoaderCircle className="animate-spin"/>}
  </main>
}

// The first visit has no setup form. Return visitors resume their own last canvas.
function Entry() {
  const navigate = useNavigate()
  const opening = useRef<Promise<string> | null>(null)
  const [error,setError] = useState("")
  useEffect(()=>{
    let current = true
    opening.current ??= call<Recent[]>("/canvases").then(async list=>{
      const last = localStorage.getItem("canvas.active")
      const active = list.find(p=>p.id===last) || list[0]
      return active?.id || (await call<{id:string}>("/canvases",{})).id
    })
    opening.current.then(key=>{if (current) navigate("/canvas/"+key,{replace:true})})
      .catch(e=>{if (current) setError(errorMessage(e))})
    return ()=>{current=false}
  },[navigate])
  return <Loading error={error}/>
}

function Open({project}: {project:string}) {
  const state = useQuery({queryKey:["canvas",project],gcTime:0,staleTime:0,queryFn:()=>call<Snapshot>(canvasPath(project))})
  const catalog = useQuery({queryKey:["canvas-catalog"],queryFn:()=>call<Catalog>(""),staleTime:0})
  const toolList = useQuery({
    queryKey:["canvas-tools"],staleTime:0,queryFn:async(): Promise<Tools>=>{
      const tools = await call<Tool[]>("/canvas-tools")
      return Object.fromEntries(tools.map(t=>[t.id, t.transport!=="server" && !browserEditor(t)
        ? {...t,unavailable:"当前浏览器客户端缺少此编辑器，请更新页面"} : t]))
    },
  })
  useEffect(()=>{
    if (state.data) localStorage.setItem("canvas.active", project)
  },[project,state.data])
  const error = state.error || catalog.error || toolList.error
  if (!state.data || !catalog.data || !toolList.data) return <Loading home error={error?.message}/>
  return <ReactFlowProvider>
    <Workspace initial={state.data} tools={toolList.data} catalog={catalog.data}/>
  </ReactFlowProvider>
}

export default function CanvasPage() {
  const {project} = useParams()
  return project ? <Open key={project} project={project}/> : <Entry/>
}
