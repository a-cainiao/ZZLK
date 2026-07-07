import { Route, Routes } from "react-router-dom"

import { HomePage, TaskInputPage } from "@/routes/home"

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      <Route path="/task" element={<TaskInputPage />} />
    </Routes>
  )
}
