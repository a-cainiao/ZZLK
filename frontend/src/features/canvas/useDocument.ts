import { useCallback, useEffect, useRef, useState } from "react"
import { errorMessage, SaveFailure, writeFrame, type Frame, type Graph, type Revision, type Snapshot } from "./model"

type Status = "clean" | "dirty" | "saving" | "failed" | "conflict"
type Command = (frame: Frame) => Frame

// Keep one immutable snapshot per edit, not per pixel or keystroke. Pending writes
// coalesce behind a single PATCH so rapid edits never race their own revision.
export function useDocument(initial: Snapshot) {
  const [frame, setFrame] = useState<Frame>(() => ({document: initial.document, layout: initial.layout}))
  const [status, setStatus] = useState<Status>("clean")
  const [error, setError] = useState("")
  const live = useRef(frame), saved = useRef(frame)
  const rev = useRef<Revision>({revision: initial.revision, layout_revision: initial.layout_revision})
  const queue = useRef<Promise<Revision> | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const back = useRef<Frame[]>([]), forward = useRef<Frame[]>([])
  const merge = useRef({key: "", when: 0})
  const conflict = useRef(false)
  const committing = useRef(false)

  const flush = useCallback((keepalive = false): Promise<Revision> => {
    window.clearTimeout(timer.current)
    if (queue.current) return queue.current
    if (conflict.current) return Promise.reject(new Error("画布版本冲突，请先下载本页草稿"))
    if (saved.current === live.current) return Promise.resolve(rev.current)
    async function drain() {
      setStatus("saving")
      try {
        while (saved.current !== live.current) {
          const current = live.current
          rev.current = await writeFrame(initial.project, current, rev.current,
            saved.current.document === current.document, keepalive)
          saved.current = current
        }
        setStatus("clean")
        setError("")
        return rev.current
      } catch (e) {
        conflict.current = e instanceof SaveFailure && e.conflict
        setStatus(conflict.current ? "conflict" : "failed")
        setError(errorMessage(e))
        throw e
      } finally {
        queue.current = null
      }
    }
    queue.current = drain()
    return queue.current
  }, [initial.project])

  const apply = useCallback((next: Frame) => {
    live.current = next
    setFrame(next)
    if (conflict.current) return
    if (!queue.current) setStatus("dirty")
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {void flush().catch(() => undefined)}, 450)
  }, [flush])

  function evaluate(prev: Frame, cmd: Command) {
    let next = cmd(prev)
    if (next === prev) return prev
    const hidden = next.layout.collapsed_groups
    if (next.document.groups !== prev.document.groups && hidden?.length) {
      const collapsed_groups = hidden.filter(key => Object.hasOwn(next.document.groups,key))
      if (collapsed_groups.length !== hidden.length) next = {...next,layout:{...next.layout,collapsed_groups}}
    }
    if (next.document.nodes.length > 500) throw new Error("画布已达 500 张卡，请新建画布")
    if (next.document.edges.length > 3000) throw new Error("画布已达 3000 条连线，请新建画布")
    return next
  }

  const change = useCallback((cmd: Command, key = "") => {
    if (committing.current) return
    const prev = live.current
    const next = evaluate(prev,cmd)
    if (next === prev) return
    if (key !== "viewport") {
      const now = Date.now()
      if (!key || key !== merge.current.key || (key !== "drag" && now - merge.current.when > 800)) {
        back.current = [...back.current.slice(-59), prev]
      }
      merge.current = {key, when: now}
      forward.current = []
    }
    apply(next)
  }, [apply])

  // A reviewed proposal must still refer to the saved inputs. Keep it out of
  // the visible graph and undo stack until the server accepts both revisions.
  async function commit(revision: number, cmd: Command) {
    const base = await flush()
    if (committing.current || base.revision !== revision || live.current !== saved.current)
      throw new Error("画布已更改，请重新生成提案")
    const prev = live.current
    const next = evaluate(prev,cmd)
    committing.current = true
    setStatus("saving")
    try {
      queue.current = writeFrame(initial.project,next,base,false,false)
      rev.current = await queue.current
      back.current = [...back.current.slice(-59), prev]
      forward.current = []
      merge.current.key = ""
      saved.current = live.current = next
      setFrame(next)
      setStatus("clean")
      setError("")
    } catch(e) {
      conflict.current = e instanceof SaveFailure && e.conflict
      setStatus(conflict.current ? "conflict" : "failed")
      setError(errorMessage(e))
      throw e
    } finally {
      queue.current = null
      committing.current = false
    }
  }

  const update = useCallback((cmd: (doc: Graph) => Graph, key = "") => {
    change(f => ({...f, document: cmd(f.document)}), key)
  }, [change])
  const endDrag = useCallback(() => { merge.current.key = "" }, [])

  const moveHistory = useCallback((redo: boolean) => {
    if (committing.current) return
    const from = redo ? forward : back, to = redo ? back : forward
    const chosen = from.current.pop()
    if (!chosen) return
    const current = live.current
    to.current.push(current)
    merge.current.key = ""
    apply({...chosen, layout: {...chosen.layout, viewport: current.layout.viewport}})
  }, [apply])

  useEffect(() => {
    const save = () => { void flush(true).catch(() => undefined) }
    const before = (event: BeforeUnloadEvent) => {
      if (!committing.current && saved.current === live.current) return
      save()
      event.preventDefault()
      event.returnValue = true
    }
    const hide = () => {if (document.hidden) save()}
    window.addEventListener("beforeunload", before)
    document.addEventListener("visibilitychange", hide)
    return () => {
      window.removeEventListener("beforeunload", before)
      document.removeEventListener("visibilitychange", hide)
      save()
    }
  }, [flush])

  const atRevision = useCallback((revision: number) =>
    !committing.current && rev.current.revision === revision && live.current.document === saved.current.document, [])
  return { frame, live, change, update, endDrag, flush, commit, status, error, atRevision,
    canUndo: !!back.current.length, canRedo: !!forward.current.length, moveHistory }
}

export type CanvasDocument = ReturnType<typeof useDocument>
