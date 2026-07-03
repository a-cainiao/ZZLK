# Frontend

React + TypeScript + Vite 前端控制台。

## 技术栈

- React + TypeScript + Vite
- Tailwind CSS
- shadcn/ui 风格源码组件
- TanStack Query
- Zustand
- React Router

## 本地运行

```powershell
npm install
npm run dev
```

默认访问：

```text
http://127.0.0.1:5173
```

如果 `5173` 被占用，可以指定其他端口：

```powershell
npx vite --host 0.0.0.0 --port 5175 --strictPort
```

后端 API 地址通过 `.env` 配置：

```env
VITE_API_BASE_URL=/api
```

开发环境下 Vite 会把 `/api/*` 代理到 `http://127.0.0.1:5000`。

## shadcn/ui

项目已初始化 shadcn 配置，组件源码位于：

```text
src/components/ui
```

查看项目识别情况：

```powershell
npx --yes --cache .\.npm-npx-cache shadcn@latest info
```

添加组件示例：

```powershell
npx --yes --cache .\.npm-npx-cache shadcn@latest add dialog table tabs input textarea label separator skeleton sonner
```

当前已安装/生成的基础组件包括 `badge`、`button`、`card`、`progress`、`dialog`、`table`、`tabs`、`input`、`textarea`、`label`、`separator`、`skeleton`、`sonner`。

## 验证

```powershell
npm run typecheck
npm run build
```

旧静态预览页已移动到 `legacy/`，例如 `legacy/preview.html`。
