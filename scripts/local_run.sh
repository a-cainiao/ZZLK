#!/bin/bash
set -e

MODE="flow"
INPUT=""
PORT=5000
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

while getopts "m:i:p:h" opt; do
  case "$opt" in
    m) MODE="$OPTARG" ;;
    i) INPUT="$OPTARG" ;;
    p) PORT="$OPTARG" ;;
    h)
      echo "Usage: $0 -m <flow|http> [-i input]"
      exit 0
      ;;
    *) exit 1 ;;
  esac
done

python "$PROJECT_ROOT/backend/src/main.py" -m "$MODE" -i "$INPUT" -p "$PORT"
