#!/bin/zsh
set -u
cd "$(dirname "$0")" || exit 1

if [[ -x ".venv/bin/python" ]]; then
  .venv/bin/python -m dona.updater --gui "$@"
elif command -v python3 >/dev/null 2>&1; then
  python3 -m dona.updater --gui "$@"
else
  echo "[ERROR] Python was not found. Please run Setup-Dona.command first."
  echo
  read -r "?Press Enter to close..."
  exit 1
fi
