import { lazy, type ComponentType } from "react"
import { Aperture, Box, Camera, Crop, FileText, Image, RotateCw, Scissors, Video, type LucideIcon } from "lucide-react"
import type { Card, Preview, RunRequest, Tool } from "./model"

// Only these explicitly bundled components may handle browser rendering. No
// module path, URL or executable code is read from a project or a tool response.
export type InspectorProps = {
  node: Card; tool: Tool; linkedText?: string
  edit: (patch: Partial<Card>, merge?: string) => void
}
type BrowserEditor = {
  Inspector?: ComponentType<InspectorProps>
  Preview: ComponentType<{quote: Preview}>
  prepare: (quote: Preview, request: RunRequest, progress: (n: number) => void, signal: AbortSignal) => Promise<FormData>
  inspect: string; confirm: string; summary: string; processing: string
  textLabel?: string
}
const editors: Record<string, BrowserEditor> = {
  "motion.title": {
    Preview: lazy(()=>import("./MotionTitle").then(m=>({default:m.MotionPreview}))),
    prepare: async (...args) => (await import("./MotionTitle")).titleFrames(...args),
    inspect: "预览片头", confirm: "渲染 MP4", summary: "5 秒 · 24 fps · 静音 MP4",
    textLabel: "片头标题",
    processing: "浏览器绘制画面，项目服务器编码静音 MP4。",
  },
  "stage.camera": {
    Inspector: lazy(()=>import("./StageEditor").then(m=>({default:m.StageEditor}))),
    Preview: lazy(()=>import("./StageEditor").then(m=>({default:m.StagePreview}))),
    prepare: async (...args) => (await import("./StageEditor")).stageFrame(...args),
    inspect: "预览机位", confirm: "保存参考图", summary: "机位参考 · JPEG",
    processing: "浏览器渲染一张参考图，布景与机位参数随版本保存。",
  },
}
const icons: Record<string, LucideIcon> = {
  "video.frame": Camera, "motion.title": Aperture, "stage.camera": Box,
  "video.trim": Scissors, "image.crop": Crop, "image.rotate": RotateCw,
}
export const cardIcons = {text: FileText, image: Image, video: Video}
export const toolIcon = (tool: Tool) => Object.hasOwn(icons,tool.id) ? icons[tool.id] : cardIcons[tool.output]
export const browserEditor = (tool: Tool): BrowserEditor | undefined =>
  tool.transport === "server" || !Object.hasOwn(editors,tool.editor) ? undefined : editors[tool.editor]
