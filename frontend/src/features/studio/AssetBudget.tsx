import type { Budgets } from "./client"
import { money } from "./VideoControls"

export function AssetBudget({ budget, kind, armed }: {
  budget?: Budgets["goal"]; kind: "images" | "videos"; armed?: boolean
}) {
  if (!budget) return null
  const { used, limits } = budget
  const count = used[kind] ?? 0
  const total = limits[kind]
  return <small>
    提交将计入待继续任务。已用及预占 {count}{total != null && " / " + total} {kind === "images" ? "张图" : "段视频"}
    {kind === "videos" && <>
      {" · "}{money(used.video_fen)}{limits.video_fen != null && " / " + money(limits.video_fen)}
      {!!used.unpriced && " · 另有 " + used.unpriced + " 笔待核价"}
    </>}。预览不占额度。{armed && "提交素材任务会取消本次自动交付。"}
  </small>
}
