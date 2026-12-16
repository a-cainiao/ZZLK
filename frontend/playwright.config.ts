import { defineConfig } from "@playwright/test"
import { existsSync } from "node:fs"
import path from "node:path"
import { randomUUID } from "node:crypto"

const root = path.resolve("..")
const venv = path.join(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python")
const python = process.env.STUDIO_PYTHON || (existsSync(venv) ? venv : "python")
const api = "http://127.0.0.1:15601"
const baseURL = "http://127.0.0.1:15602"
const local = { STUDIO_LOCAL_SESSION: randomUUID(), STUDIO_LOCAL_ORIGIN: baseURL }

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  outputDir: "../runtime/ui-tests",
  use: { baseURL, viewport: { width: 1440, height: 900 }, screenshot: "only-on-failure" },
  webServer: [
    {
      command:
        '"' +
        python +
        '" -m uvicorn main:app --app-dir backend/src --host 127.0.0.1 --port 15601 --log-level warning',
      cwd: root,
      url: api + "/studio",
      stdout: "ignore",
      stderr: "pipe",
      reuseExistingServer: false,
      env: {
        ...local,
        STUDIO_MEMORY_ONLY: "1",
        PYTHON_DOTENV_DISABLED: "1",
        PYTHONUTF8: "1",
        STUDIO_DB: path.join(root, "runtime", "ui-" + randomUUID() + ".sqlite3"),
        LLM_PROVIDER: "mock",
        MEDIA_PROVIDER: "mock",
        OBJECT_STORAGE_PROVIDER: "local",
        STORAGE_PROVIDER: "local",
        REDIS_ENABLED: "false",
        STUDIO_ENABLE_LLM: "false",
        STUDIO_ENABLE_REAL_MEDIA: "false",
        MEDIA_ALLOW_REAL_IMAGES: "false",
        MEDIA_ALLOW_REAL_VIDEO: "false",
      },
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 15602 --strictPort",
      url: baseURL,
      env: { ...local, STUDIO_API_TARGET: api, VITE_API_BASE_URL: "/api" },
      reuseExistingServer: false,
    },
  ],
})
