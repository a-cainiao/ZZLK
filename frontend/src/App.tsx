import { Navigate, Route, Routes } from "react-router-dom"

import Studio from "@/features/studio/Studio"

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Studio />} />
      <Route path="*" element={<Navigate replace to="/" />} />
    </Routes>
  )
}
