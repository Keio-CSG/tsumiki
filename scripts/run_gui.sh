#!/usr/bin/env bash
# Launch TSUMIKI-GUI (Analog Schematic & SKY130 Layout Co-Design Workbench)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

HOST="${TSUMIKI_GUI_HOST:-127.0.0.1}"
PORT="${TSUMIKI_GUI_PORT:-7860}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
exec "$PYTHON_BIN" -B -m gui.server --host "$HOST" --port "$PORT" "$@"
