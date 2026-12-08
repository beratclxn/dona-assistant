#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "[ERROR] .venv not found. Please run Setup-Dona.command first."
  read -r -p "Press Enter to close..."
  exit 1
fi

echo "=============================================="
echo "  Dona - Smart Motherlike Home Assistant"
echo "  Admin Panel: http://127.0.0.1:8765"
echo "=============================================="
echo
echo "Choose launch mode:"
echo "  [1] Voice + Live Arduino Nano + Admin Panel"
echo "  [2] Voice + Mock Sensors + Admin Panel (No Arduino needed)"
echo "  [3] Admin Panel Only (Instant Dashboard, no AI weights)"
echo "  [4] Physical Reachy Mini + Live Arduino Nano + Admin Panel"
echo "  [5] Reachy Mini 3D Simulation (--sim) + Mock Sensors + Admin Panel"
echo "  [6] Reachy Mini 3D Simulation (--sim) + Live Arduino Nano + Admin Panel"
echo
read -r -p "Enter choice [1-6] (default 2): " MODE
MODE="${MODE:-2}"

SIM_PID=""
cleanup() {
  if [ -n "${SIM_PID}" ]; then
    kill "${SIM_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

start_sim_daemon() {
  echo "Launching Reachy Mini MuJoCo simulation daemon in background..."
  .venv/bin/mjpython -m reachy_mini.daemon.app.main --sim >/tmp/reachy-sim.log 2>&1 &
  SIM_PID=$!
  echo "Waiting for Reachy Mini daemon on http://127.0.0.1:8000 ..."
  for _ in $(seq 1 30); do
    if curl -sf http://127.0.0.1:8000/docs >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
}

case "${MODE}" in
  1) ARGS=(--no-robot) ;;
  2) ARGS=(--no-robot --mock-sensors) ;;
  3) ARGS=(--ui-only --mock-sensors) ;;
  4) ARGS=() ;;
  5)
    start_sim_daemon
    ARGS=(--mock-sensors)
    ;;
  6)
    start_sim_daemon
    ARGS=()
    ;;
  *) ARGS=(--no-robot --mock-sensors) ;;
esac

(sleep 2 && open "http://127.0.0.1:8765") &
.venv/bin/python -m dona.main "${ARGS[@]}"
