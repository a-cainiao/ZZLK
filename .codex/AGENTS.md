# Codex Local Instructions

## Command Runtime

- On Windows local development, prefer running shell commands through `cmd`.
- Use the conda environment `zzlk` for Python backend commands.
- Prefer direct interpreter calls when possible:

```cmd
C:\Users\Administrator\.conda\envs\zzlk\python.exe backend\src\main.py -m http -p 5000
```

- If using conda explicitly, run commands in `zzlk`:

```cmd
conda activate zzlk
python backend\src\main.py -m http -p 5000
```

## Notes

- Avoid relying on the default PowerShell Python environment for backend execution.
- PowerShell profile/conda initialization may print noisy startup errors; prefer `cmd /d /c` or the direct `zzlk` Python executable for reliable command execution.
