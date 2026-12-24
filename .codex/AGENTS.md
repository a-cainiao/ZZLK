# 映作本地开发环境

项目分工和验证命令见[根目录开发指南](../AGENTS.md)。以下示例从仓库根目录执行。

Windows 下优先使用项目的 Python 3.12 解释器。仓库已有虚拟环境时，可以直接检查前后端连接。

```cmd
.venv\Scripts\python.exe scripts\studio_dev.py --check
```

使用 conda 时，在已初始化的终端中激活 `zzlk`。PowerShell 加载配置出错时可以使用已配置 conda 的命令提示符或直接调用环境中的 Python。

```cmd
conda activate zzlk
python scripts\studio_dev.py
```

Linux 下项目虚拟环境的解释器通常位于 `.venv/bin/python`。Playwright 默认查找项目虚拟环境，使用其他环境时可通过 `STUDIO_PYTHON` 指定解释器。不要将个人账户路径写入仓库。
