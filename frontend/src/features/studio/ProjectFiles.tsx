import { useState } from "react"
import { Archive, FileCheck2, FolderOpen, LoaderCircle, ShieldCheck, TriangleAlert } from "lucide-react"
import { apiBase, call, fileSize, type FileAudit, type FileIssue, type Project } from "./client"
import "./project-files.css"

type Props = {
  project: Project
  disabled: boolean
  report?: FileAudit
  setReport: (report?: FileAudit) => void
  perform: (action: () => Promise<void>) => Promise<void>
  repaired: (next: Project) => Promise<void>
  opened: (next: Project) => Promise<void>
}

const reasons = { missing: "已缺失", changed: "内容变化", conflict: "版本记录冲突", unavailable: "无法读取" }

export default function ProjectFiles({ project, disabled, report, setReport, perform, repaired, opened }: Props) {
  const path = "/projects/" + project.id
  const { revision } = project
  const audit = report?.revision === revision ? report : undefined
  const [busy, setBusy] = useState("")
  const [notice, notify] = useState("")
  const [pending, choose] = useState<{items: FileIssue[]; file: File}>()
  const [selected, select] = useState<FileIssue[]>([])
  const recoverable = audit?.issues.filter(item => item.receipt) || []
  const batch = selected.filter(item => recoverable.includes(item))
  const changeSelection = (items: FileIssue[]) => {
    choose(undefined)
    select(items)
  }

  function run(label: string, action: () => Promise<void>) {
    if (disabled || busy) return
    notify("")
    setBusy(label)
    void perform(action).finally(() => setBusy(""))
  }
  async function check(version: number) {
    changeSelection([])
    setReport(undefined)
    setReport(await call<FileAudit>(path + "/files/check", { revision: version }))
  }
  function upload(file: File, items?: FileIssue[]) {
    run(items ? "正在核对原件…" : "正在恢复项目…", async () => {
      const body = new FormData()
      body.set("file", file)
      if (!items) return opened(await call<Project>("/projects/import", body))
      if (!items.length || items.some(item => !recoverable.includes(item))) throw new Error("请重新检查工程文件")
      body.set("selection", JSON.stringify({revision, items: items.map(({name, receipt}) => ({name, receipt}))}))
      const next = await call<Project>(path + "/files/restore", body)
      const label = items.length === 1 ? items[0].label : " " + items.length + " 个工程文件"
      notify("已补回" + label + (items.some(item => item.status === "changed") ? "，异常副本已保留" : "") + " · v" + next.revision)
      choose(undefined)
      await repaired(next)
      await check(next.revision)
    })
  }
  const blocked = disabled || !!busy
  return <section className="pr-preview project-files" aria-label="工程文件">
    <div className="pr-row">
      <button className="vs-secondary" disabled={blocked} onClick={() => run("正在检查文件…", () => check(revision))}>
        <FileCheck2 size={15}/>{audit ? "重新检查" : "检查工程文件"}
      </button>
      {audit && (audit.issues.length > 0 || audit.over_limit)
        ? <button className="vs-secondary" disabled><Archive size={15}/> 下载工程包</button>
        : <a className="vs-secondary" href={apiBase + path + "/bundle?revision=" + revision} download>
            <Archive size={15}/> 下载工程包
          </a>}
      <label className="vs-secondary"><FolderOpen size={15}/> 恢复为新项目
        <input type="file" className="sr-only" aria-label="导入工程包" accept=".zip" disabled={blocked}
          onChange={e => {
            const file = e.target.files?.[0]
            e.target.value = ""
            if (file) upload(file)
          }}/>
      </label>
    </div>
    <small>ZIP 保留当前版本、项目记忆、对话及关联媒体，最大 2 GiB。历史检查点、付费授权和运行状态不随包迁移。</small>
    {busy && <b className="pr-row" role="status"><LoaderCircle size={15} className="animate-spin"/>{busy}</b>}
    {notice && <b role="status" className="file-success">{notice}</b>}
    {audit && <>
      <div className="pr-row file-summary" role="status" data-warning={!!audit.issues.length || audit.over_limit}>
        {audit.issues.length || audit.over_limit ? <TriangleAlert size={16}/> : <ShieldCheck size={16}/>}
        <strong>{audit.count ? audit.issues.length ? audit.issues.length + " 个文件异常" : "文件齐全" : "暂无关联文件"}</strong>
        <span>v{revision} · {audit.count} 个文件 · {fileSize(audit.total_bytes)}</span>
        <span>摘要一致 {audit.verified}{audit.unchecked > 0 && " · 缺少原摘要 " + audit.unchecked}</span>
      </div>
      {audit.over_limit && <small>超出工程包上限（2 GiB 或 4096 个文件），无法打包。</small>}
      {audit.issues.length > 0 && <>
        <small>补齐后可重新打包。可选原文件或旧工程包，逐项核对 SHA-256。内容变化的文件会另存为 .bak，保留项目记录。</small>
        {recoverable.length > 1 && <div className="pr-row">
          <button className="vs-secondary" disabled={blocked}
            onClick={() => changeSelection(batch.length === recoverable.length ? [] : recoverable)}>
            {batch.length === recoverable.length ? "取消全选" : "全选可补回项"}
          </button>
          <label className="vs-secondary"><Archive size={14}/>选取备份包 · {batch.length} 项
            <input className="sr-only" type="file" accept=".zip" aria-label="选择批量补回工程包"
              disabled={blocked || !batch.length} onChange={e => {
                const file = e.target.files?.[0]
                e.target.value = ""
                if (file) choose({file, items: batch})
              }}/>
          </label>
        </div>}
        <div className="file-issues">
          {audit.issues.map(issue => <div key={issue.name}>
            <div className="pr-row">
              <b>{recoverable.length > 1 && issue.receipt &&
                <input type="checkbox" aria-label={"批量选择 · " + issue.label} checked={batch.includes(issue)}
                  disabled={blocked} onChange={e => changeSelection(e.target.checked
                    ? [...batch, issue] : batch.filter(row => row !== issue))}/>}
                {issue.label} · {reasons[issue.status]}</b>
              {issue.receipt && <label className="vs-secondary">
                <FolderOpen size={14}/>选择原件
                <input className="sr-only" type="file" aria-label={"选择原件 · " + issue.label} disabled={blocked}
                  accept={".zip," + issue.name.slice(issue.name.lastIndexOf("."))}
                  onChange={e => {
                    const file = e.target.files?.[0]
                    e.target.value = ""
                    if (file) {
                      select([])
                      choose({items:[issue], file})
                    }
                  }}/>
              </label>}
            </div>
            <code>{issue.name}</code>
            {issue.sha256 && <small>SHA-256 · {issue.sha256}</small>}
            {!issue.receipt && <small>无法确认原件，请检查访问权限、文件大小与历史版本。</small>}
          </div>)}
        </div>
        {pending && pending.items.every(item => recoverable.includes(item)) && <div className="pr-row file-confirm">
            <b>{pending.file.name} · {fileSize(pending.file.size)} · {pending.items.length > 1
            ? "仅补回已选 " + pending.items.length + " 项" : pending.items[0].label}</b>
          <button className="vs-secondary" disabled={blocked} onClick={() => choose(undefined)}>取消</button>
          <button className="vs-primary" disabled={blocked} onClick={() => upload(pending.file, pending.items)}>确认补回</button>
        </div>}
      </>}
    </>}
  </section>
}
