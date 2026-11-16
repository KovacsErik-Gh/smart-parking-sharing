#!/usr/bin/env bash
# Pornește broker de dev, backend, simulatoare și dashboard. Ctrl+C oprește tot.
cd "$(dirname "$0")"
PY=${PY:-.venv/bin/python}
trap 'kill $(jobs -p) 2>/dev/null' EXIT
$PY tools/dev_broker.py & sleep 2
$PY -m uvicorn backend.app:app --port 8000 & sleep 2
$PY -m simulator.spot_simulator --spots "${SPOTS:-5}" &
$PY -m simulator.gate_simulator &
$PY -m streamlit run dashboard/dashboard.py --server.headless true
