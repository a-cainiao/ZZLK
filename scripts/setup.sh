#!/bin/bash
set -eo pipefail

if command -v uv >/dev/null 2>&1 && [ -f "pyproject.toml" ]; then
  uv sync --frozen || uv sync
elif [ -f "requirements.txt" ]; then
  python -m pip install -r requirements.txt
else
  echo "No dependency file found"
  exit 1
fi
