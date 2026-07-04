import { create } from "zustand"

import type { AssetItem, ProductionPlan, RunWorkflowResponse, StageName } from "@/api/client"

type WorkflowStore = {
  draftRequest: string
  productionPlan: Required<Pick<ProductionPlan, "title" | "style" | "target_platform" | "audience" | "objective" | "video_ratio" | "resolution">> & {
    duration_seconds: string
    requirementsText: string
    negativePromptsText: string
  }
  commonRequirementsText: string
  assetLibraryPath: string
  uploadedAssets: AssetItem[]
  feedbackStage: StageName
  feedbackInstruction: string
  targetSceneIndexesText: string
  lastRunResult: RunWorkflowResponse | null
  setDraftRequest: (value: string) => void
  setProductionPlanField: (field: keyof WorkflowStore["productionPlan"], value: string) => void
  setCommonRequirementsText: (value: string) => void
  setAssetLibraryPath: (value: string) => void
  setUploadedAssets: (assets: AssetItem[]) => void
  setFeedbackStage: (value: StageName) => void
  setFeedbackInstruction: (value: string) => void
  setTargetSceneIndexesText: (value: string) => void
  setLastRunResult: (result: RunWorkflowResponse | null) => void
}

export const useWorkflowStore = create<WorkflowStore>((set) => ({
  draftRequest: "制作一个关于城市夜景的宣传视频",
  productionPlan: {
    title: "",
    style: "",
    target_platform: "douyin",
    audience: "",
    objective: "",
    duration_seconds: "",
    video_ratio: "9:16",
    resolution: "1080p",
    requirementsText: "竖屏构图\n主体居中\n字幕安全区",
    negativePromptsText: "无水印\n避免错误文字\n人物手指正常",
  },
  commonRequirementsText: "无水印\n避免错误文字\n人物手指正常",
  assetLibraryPath: "",
  uploadedAssets: [],
  feedbackStage: "retry_loop",
  feedbackInstruction: "",
  targetSceneIndexesText: "",
  lastRunResult: null,
  setDraftRequest: (value) => set({ draftRequest: value }),
  setProductionPlanField: (field, value) =>
    set((state) => ({
      productionPlan: {
        ...state.productionPlan,
        [field]: value,
      },
    })),
  setCommonRequirementsText: (value) => set({ commonRequirementsText: value }),
  setAssetLibraryPath: (value) => set({ assetLibraryPath: value }),
  setUploadedAssets: (assets) => set({ uploadedAssets: assets }),
  setFeedbackStage: (value) => set({ feedbackStage: value }),
  setFeedbackInstruction: (value) => set({ feedbackInstruction: value }),
  setTargetSceneIndexesText: (value) => set({ targetSceneIndexesText: value }),
  setLastRunResult: (result) => set({ lastRunResult: result }),
}))
