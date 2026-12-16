#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")"

if [ -x ".venv/bin/python" ]; then
  .venv/bin/python -m dona.updater
elif command -v python3 >/dev/null 2>&1; then
  python3 -m dona.updater
else
  echo "[ERROR] Python was not found. Please run Setup-Dona.command first."
fi

echo
read -r -p "Press Enter to close..."
