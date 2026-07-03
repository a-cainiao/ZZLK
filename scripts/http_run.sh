#!/bin/bash
set -e

PORT=5000
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

while getopts "p:h" opt; do
  case "$opt" in
    p) PORT="$OPTARG" ;;
    h)
      echo "Usage: $0 -p <port>"
      exit 0
      ;;
    *) exit 1 ;;
  esac
done

python "$PROJECT_ROOT/backend/src/main.py" -m http -p "$PORT"
