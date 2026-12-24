import path from "node:path"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/three/build/three.core.js")) return "three-core"
          if (id.includes("/node_modules/@xyflow/")) return "canvas"
          if (/\/node_modules\/(react|react-dom|react-router|react-router-dom|@tanstack)\//.test(id)) return "react"
        },
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.STUDIO_API_TARGET || "http://127.0.0.1:5000",
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (out, req) => {
            out.removeHeader("x-studio-local")
            const origin = process.env.STUDIO_LOCAL_ORIGIN
            const secret = process.env.STUDIO_LOCAL_SESSION
            if (!origin || !secret || !req.url?.startsWith("/studio")) return
            if (req.socket.remoteAddress !== "127.0.0.1" || req.headers.host !== new URL(origin).host) return
            if (req.headers.origin && req.headers.origin !== origin) return
            if (req.headers["sec-fetch-site"] !== "same-origin") return
            if (req.method !== "GET" && req.headers.origin !== origin) return
            out.setHeader("X-Studio-Local", secret)
          })
        },
        rewrite: (value) => value.replace(/^\/api/, ""),
      },
    },
  },
})
