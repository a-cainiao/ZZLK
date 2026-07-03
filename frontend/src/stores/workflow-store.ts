import { create } from "zustand"

type WorkflowStore = {
  draftRequest: string
  setDraftRequest: (value: string) => void
}

export const useWorkflowStore = create<WorkflowStore>((set) => ({
  draftRequest: "制作一个关于城市夜景的宣传视频",
  setDraftRequest: (value) => set({ draftRequest: value }),
}))
