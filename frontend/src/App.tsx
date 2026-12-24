import { lazy, Suspense } from "react"
import { Navigate, Route, Routes } from "react-router-dom"

const Studio = lazy(() => import("@/features/studio/Studio"))
const CanvasPage = lazy(() => import("@/features/canvas/CanvasPage"))

export default function App() {
  return (
    <Suspense fallback={<main className="grid h-dvh place-items-center bg-zinc-950 text-white">映作</main>}>
      <Routes>
        <Route path="/canvas/:project?" element={<CanvasPage />} />
        <Route path="/studio" element={<Studio />} />
        <Route path="*" element={<Navigate replace to="/canvas" />} />
      </Routes>
    </Suspense>
  )
}
