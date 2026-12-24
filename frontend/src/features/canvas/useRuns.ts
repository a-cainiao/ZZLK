import { useCallback, useEffect, useRef, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { call } from "../studio/client"
import {
  canvasPath, errorMessage, id, resolveTool, withAsset, type Asset, type History, type Preview,
  type RunRequest, type Snapshot, type Tools,
} from "./model"
import type { CanvasDocument } from "./useDocument"
import { browserEditor } from "./toolEditors"

type Review = { node: string; real: boolean; preview?: Preview; error?: string; busy?: boolean; progress?: number }

export function useRuns(initial: Snapshot, store: CanvasDocument, tools: Tools, notify: (text: string) => void) {
  const {live, flush, atRevision, update} = store
  const project = initial.project
  const path = canvasPath(project)
  const client = useQueryClient()
  const [review, setReview] = useState<Review>()
  const [pending, setPending] = useState("")
  const [retrieving,setRetrieving] = useState(false)
  const inspecting = useRef(0)
  const submitting = useRef(false)
  const rendering = useRef<AbortController | null>(null)
  useEffect(()=>()=>rendering.current?.abort(),[])
  const settled = useRef(new Set<string>())
  const key = ["canvas-history", project]
  const history = useQuery({
    queryKey: key, queryFn: () => call<History>(path + "/history"),
    initialData: () => ({assets: initial.assets, runs: initial.runs}),
    staleTime: 0, gcTime: 0, refetchOnWindowFocus: true,
    refetchInterval: q => pending || q.state.data?.runs.some(r => r.status === "running") ? 900 : false,
  })
  const {assets, runs} = history.data
  const record = useCallback((asset: Asset) => {
    // An earlier history response may not include this upload yet.
    void client.cancelQueries({queryKey:["canvas-history",project],exact:true})
    client.setQueryData<History>(["canvas-history", project], old => old && !old.assets.some(a => a.id === asset.id)
      ? {...old, assets: [...old.assets, asset]} : old)
  }, [client, project])

  useEffect(() => {
    for (const run of runs) {
      if (run.status === "running") continue
      // A focus refetch may see the completed task before POST /run returns.
      const active = pending === run.id
      if (active) setPending("")
      if (settled.current.has(run.id)) continue
      settled.current.add(run.id)
      if (run.status === "failed") {
        if (active) notify(run.detail || "没有生成结果，请检查任务记录")
        continue
      }
      const asset = assets.find(a => a.id === run.id)
      const target = live.current.document.nodes.find(n => n.id === run.node_id)
      // Refresh can happen after the provider accepted the job and before the
      // browser chose its result. Attach once only to the original saved draft.
      if (asset && target && !resolveTool(tools,target).readonly && atRevision(run.revision) && target.asset_id !== asset.id) {
        update(doc => withAsset(doc, tools, run.node_id, asset))
        if (active) notify(asset.origin === "mock" ? "模拟完成，已加入历史版本" : "已生成新版本")
      } else if (active) notify("画布已更改，结果保留在素材历史中")
    }
  }, [runs, assets, pending, atRevision, update, live, notify, tools])

  function close() {
    if (rendering.current) {
      rendering.current.abort()
      setReview(undefined)
      return
    }
    if (submitting.current) return
    inspecting.current++
    setReview(undefined)
  }

  async function inspect(node: string, real = false) {
    const current = ++inspecting.current
    setReview({node, real, busy: true})
    try {
      const {revision} = await flush()
      const request: RunRequest = {request_id: id(), node_id: node, real, revision}
      const preview = await call<Preview>(path + "/preview", request)
      if (current === inspecting.current) setReview({node, real, preview})
    } catch (e) {
      if (current === inspecting.current) setReview({node, real, error: errorMessage(e)})
    }
  }

  async function submit() {
    const p = review?.preview
    if (!review || !p?.confirmation || submitting.current) return
    submitting.current = true
    setReview({...review, busy: true, error: ""})
    const {request_id, node_id, revision, real} = p
    try {
      await flush()
      if (!atRevision(revision)) throw new Error("画布内容已改变，请重新预览")
      const request={request_id, node_id, revision, real}
      const renderer=browserEditor(tools[p.tool])
      if (renderer) {
        const controller = new AbortController()
        rendering.current=controller
        const body=await renderer.prepare(p,request,progress=>setReview(r=>r && {...r,progress}),controller.signal)
        rendering.current=null
        if(!atRevision(revision))throw new Error("画布已更改，渲染帧未提交")
        await call(path + "/frames/run",body,p.confirmation,p.models_revision)
      } else {
        await call(path + "/run",request,p.confirmation,p.models_revision)
      }
      setPending(request_id)
      setReview(undefined)
      void history.refetch()
    } catch (e) {
      if(rendering.current?.signal.aborted)return
      setReview({...review, error: errorMessage(e)})
      void history.refetch()
    } finally {
      rendering.current=null
      submitting.current = false
    }
  }

  async function recover(key:string) {
    if(retrieving || pending)return
    setRetrieving(true)
    try {
      await call(path+"/runs/"+key+"/recover/run",{})
      await history.refetch()
      settled.current.delete(key)
      setPending(key)
    }catch(e){notify(errorMessage(e))}
    finally{setRetrieving(false)}
  }
  return {assets, runs, record, review, close, inspect, submit, recover, reload: history.refetch,
    running: retrieving || Boolean(pending) || runs.some(r => r.status === "running"),
    historyError: history.error?.message}
}
export type CanvasRuns = ReturnType<typeof useRuns>
