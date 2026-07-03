# Backend

LangGraph + FastAPI 后端。

## Run

```powershell
python backend/src/main.py -m flow -i "制作一个关于城市夜景的宣传视频"
python backend/src/main.py -m http -p 5000
```

配置统一从根目录 `.env` 读取。复制 `.env.example` 后修改即可，真实密钥不要提交。

提示词统一存放在 `backend/prompts/*.md`。每个文件用 `## System`、`## User` 或自定义二级标题分段，并支持 Jinja 占位符。

## Test

```powershell
python backend/tests/smoke_test.py
```
