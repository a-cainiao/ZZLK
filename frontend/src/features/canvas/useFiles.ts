import { useRef, useState } from "react"
import { apiBase, call } from "../studio/client"
import {
  canvasPath, errorMessage, insert, makeCard, upload, withAsset, type Asset, type Card, type Point,
  type Source, type Tools,
} from "./model"
import type { CanvasDocument } from "./useDocument"
import type { CanvasRuns } from "./useRuns"

const pictures = ".jpg,.jpeg,.png,.webp"
const movies = ".mp4,.mov,.mkv,.webm"
export function useFiles({project, store, tools, runs, center, placed, notify, open}: {
  project: string; store: CanvasDocument; tools: Tools; runs: CanvasRuns; center:()=>Point
  placed: (key:string)=>void; notify:(message:string)=>void; open:(id:string)=>void
}) {
  const input = useRef<HTMLInputElement>(null)
  const target = useRef<Card | "bundle" | undefined>(undefined)
  const [busy, setBusy] = useState("")
  function choose(node?:Card|"bundle") {
    const el = input.current
    if (!el || busy) return
    target.current=node
    el.multiple=!node
    el.accept=node==="bundle"?".zip":node?.kind==="image"?pictures:node?.kind==="video"?movies:pictures+","+movies
    el.value=""
    el.click()
  }
  async function addFiles(files: File[], point: Point, node?:Card|"bundle") {
    if (busy || !files.length) return
    setBusy("正在导入")
    try {
      if (node==="bundle") {
        await store.flush()
        const data=new FormData()
        data.set("file",files[0])
        const restored=await call<{id:string}>("/projects/import",data)
        open(restored.id)
        return
      }
      for (const [i,file] of files.entries()) {
        setBusy("正在上传 "+(i+1)+" / "+files.length)
        const kind = /\.(mp4|mov|mkv|webm)$/i.test(file.name)?"video":"image"
        if(kind==="image" && !/\.(png|jpe?g|webp)$/i.test(file.name) && !/^image\/(png|jpeg|webp)$/.test(file.type))
          throw new Error("支持 JPG、PNG、WebP、MP4、MOV、MKV 和 WebM")
        if(node && node.kind!==kind) throw new Error("上传文件类型与节点不匹配")
        if (file.size>(kind==="image"?12:256)*1024*1024) throw new Error("单张图片最大 12 MiB，单段视频最大 256 MiB")
        const n = node || makeCard(store.live.current.document,tools[kind],file.name)
        const asset = await upload(project,n.id,file)
        runs.record(asset)
        if(node) {
          const current=store.live.current.document.nodes.find(t=>t.id===node.id)
          if(!current || current.asset_id!==node.asset_id) {
            notify("上传期间节点已更改，请从素材历史中取回新文件")
            return
          }
          store.update(d=>withAsset(d,tools,node.id,asset))
        } else {
          store.change(f=>insert(f,{...n,asset_id:asset.id}, {x:point.x+(i%3)*365,y:point.y+Math.floor(i/3)*300}))
        }
        placed(n.id)
      }
    } catch(e){notify(errorMessage(e))}
    finally{setBusy("")}
  }
  async function addSource(source: Source) {
    if (busy) return
    setBusy("正在添加素材")
    const card=makeCard(store.live.current.document,tools[source.kind],source.name)
    try {
      const asset=await call<Asset>(canvasPath(project)+"/library",{key:source.key,node_id:card.id})
      runs.record(asset)
      store.change(f=>insert(f,{...card,asset_id:asset.id},center()))
      placed(card.id)
    }catch(e){notify(errorMessage(e))}
    finally{setBusy("")}
  }
  async function bundle() {
    if (busy) return
    setBusy("正在打包项目")
    try {
      const saved=await store.flush()
      const filename=store.live.current.document.title+".zip"
      const state=await call<{project_revision:number}>(canvasPath(project)+"/edit")
      const query=new URLSearchParams({
        revision:String(state.project_revision),
        canvas_revision:String(saved.revision),
        layout_revision:String(saved.layout_revision),
      })
      const res=await fetch(apiBase+"/projects/"+project+"/bundle?"+query)
      if (!res.ok) throw new Error((await res.json().catch(()=>null))?.detail || "无法创建工程包")
      const el=document.createElement("a")
      el.href=URL.createObjectURL(await res.blob())
      el.download=filename
      el.click()
      window.setTimeout(()=>URL.revokeObjectURL(el.href),3000)
    } catch(e){notify(errorMessage(e))}
    finally{setBusy("")}
  }
  return {input,choose,addFiles,busy,addSource,bundle,
    selected:(files:File[])=>addFiles(files,center(),target.current)}
}
