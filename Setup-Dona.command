#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "=============================================="
echo "  Dona - Smart Home Assistant macOS Setup"
echo "=============================================="
echo

if command -v brew >/dev/null 2>&1; then
  if ! command -v espeak-ng >/dev/null 2>&1; then
    echo "Installing espeak-ng via Homebrew..."
    brew install espeak-ng
  else
    echo "espeak-ng already installed."
  fi
fi

if [ ! -x ".venv/bin/python" ]; then
  if command -v uv >/dev/null 2>&1; then
    echo "Creating Python 3.12 .venv with uv..."
    uv venv --python 3.12 .venv
  elif command -v python3.12 >/dev/null 2>&1; then
    echo "Creating Python 3.12 .venv..."
    python3.12 -m venv .venv
  else
    echo "[ERROR] Neither uv nor python3.12 was found. Install Python 3.12 or uv first."
    read -r -p "Press Enter to exit..."
    exit 1
  fi
fi

echo "Installing macOS MLX + Reachy Mini dependencies..."
if command -v uv >/dev/null 2>&1; then
  uv pip install --python .venv/bin/python -r requirements.txt "reachy-mini[mujoco]"
  uv pip install --no-deps --python .venv/bin/python -e .
else
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt "reachy-mini[mujoco]"
  .venv/bin/pip install --no-deps -e .
fi

REACHY_APPS_PY="$HOME/Library/Application Support/com.pollen-robotics.reachy-mini/apps_venv/bin/python"
if [ -x "$REACHY_APPS_PY" ]; then
  echo "Registering Dona inside Reachy Mini Control.app..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$REACHY_APPS_PY" -e . || true
  else
    "$REACHY_APPS_PY" -m pip install -e . || true
  fi
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "Created .env from .env.example."
fi

echo
echo "=============================================="
echo "  Setup complete! Double-click Start-Dona.command"
echo "=============================================="
read -r -p "Press Enter to close..."
