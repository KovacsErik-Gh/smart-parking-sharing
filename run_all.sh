#!/usr/bin/env bash
# Pornește brokerul de dev, backend, simulatoare și dashboard (fără Docker). Ctrl+C oprește tot.
#   ./run_all.sh              # broker anonim pe 1883 (dezvoltare rapidă)
#   SECURE=1 ./run_all.sh     # broker cu TLS (8883) + parole + ACL, fiecare nod cu rolul lui
cd "$(dirname "$0")"
PY=${PY:-.venv/bin/python}
[ -f secrets/app.env ] || $PY tools/gen_security.py
[ -f models/occupancy.joblib ] || $PY -m ml.train --model-only
set -a; . secrets/app.env; . secrets/provisioning.env; . secrets/demo.env; . secrets/mqtt_users.env; set +a
trap 'kill $(jobs -p) 2>/dev/null' EXIT

if [ "$SECURE" = "1" ]; then
  export SECURE=1 MQTT_PORT=8883 MQTT_CA=secrets/ca.crt
  as() { local role=$1; shift; local var="MQTT_PASSWORD_$(echo "$role" | tr a-z A-Z)"
         MQTT_USER=$role MQTT_PASSWORD=${!var} "$@"; }
else
  as() { shift; "$@"; }
fi

$PY tools/dev_broker.py & sleep 2
as backend $PY -m uvicorn backend.app:app --port 8000 & sleep 3
as sensor $PY -m simulator.spot_simulator --spots "${SPOTS:-5}" &
as gate $PY -m simulator.gate_simulator &
$PY tools/seed.py
echo "Dashboard: http://localhost:8501  (utilizatori: ana, bob = proprietari; dan, eva = șoferi; parola în secrets/demo.env)"
$PY -m streamlit run dashboard/dashboard.py --server.headless true
