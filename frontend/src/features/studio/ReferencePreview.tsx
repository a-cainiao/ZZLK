import { useState } from "react"
import { Download, Maximize2 } from "lucide-react"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { referenceUrl } from "./client"
import "./reference-preview.css"

export function frameKey(value: unknown) {
  if (typeof value !== "string") return ""
  return /^studio-reference:\/\/([a-f0-9]{64}\.(?:png|jpg|webp))$/.exec(value)?.[1] || ""
}

type Props = {
  projectId: string
  imageKey: string
  title: string
}

export function ReferencePreview({ projectId, imageKey, title }: Props) {
  const [open, show] = useState(false)
  const [dimensions, size] = useState("")
  const [missing, markMissing] = useState(false)
  const url = referenceUrl(projectId, imageKey)
  const filename = title + "." + imageKey.split(".").pop()
  if (missing) return <span className="inspect-warning">{title}文件已缺失，请重新导入。</span>
  return (
    <div className="ref-view">
      <button type="button" onClick={() => show(true)} aria-label={"查看" + title}>
        <img
          src={url}
          alt={title}
          loading="lazy"
          onError={() => markMissing(true)}
          onLoad={({ currentTarget: img }) => size(img.naturalWidth + " × " + img.naturalHeight)}
        />
        <Maximize2 size={16} />
      </button>
      <a href={url} download={filename} aria-label={"下载" + title}>
        <Download size={13} />{title}
      </a>
      <Dialog open={open} onOpenChange={show}>
        <DialogContent className="vs-modal ref-modal">
          <DialogTitle>{title}</DialogTitle>
          <img src={url} alt={title + "原图"} />
          <div className="vs-foot">
            <DialogDescription>{dimensions}</DialogDescription>
            <a className="vs-secondary" href={url} download={filename}><Download size={14} />下载原图</a>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
