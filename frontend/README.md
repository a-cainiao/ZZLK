# Frontend

React + TypeScript + Vite 导演工作台。首页使用同一份项目数据展示导演对话、制作流程、素材库和素材画布。旧控制台、旧状态仓库及静态预览页已移除。

## 技术栈

- React + TypeScript + Vite
- Tailwind CSS
- shadcn/ui 风格源码组件
- TanStack Query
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

新增组件时按需安装。例如需要表格时运行以下命令。

```powershell
npx --yes --cache .\.npm-npx-cache shadcn@latest add table
```

工作台使用的基础组件包括 `button`、`dialog` 和 `input`。

## 验证

```powershell
npm run typecheck
npm run build
```

工作台从 `src/features/studio/Studio.tsx` 进入。制作画布按后端依赖执行，素材画布允许自由连线。使用 `npm run test:studio` 在独立的本地模拟环境验证工作台。只调试素材库时使用 `npm run test:studio -- studio-assets.spec.ts`。
