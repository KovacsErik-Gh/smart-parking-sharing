#!/usr/bin/env bash
# Demo (aprox. 4-5 minute): pornește sistemul, populează date și parcurge fluxul listare -> rezervare -> deschidere -> ack.
#   ./demo.sh            # pornește tot (run_all.sh) în fundal, apoi rulează scenariul
cd "$(dirname "$0")"
PY=${PY:-.venv/bin/python}
[ -f secrets/app.env ] || $PY tools/gen_security.py
[ -f models/occupancy.joblib ] || $PY -m ml.train --model-only
set -a; . secrets/demo.env; set +a
./run_all.sh > ${TMPDIR:-/tmp}/smart-parking-demo.log 2>&1 &
RUN=$!; trap 'kill $RUN 2>/dev/null; pkill -P $RUN 2>/dev/null' EXIT
for i in $(seq 1 30); do curl -sf localhost:8000/health >/dev/null && break; sleep 1; done
sleep 6   # lasă senzorii să raporteze
H='content-type: application/json'
login() { curl -s -XPOST localhost:8000/auth/login -H "$H" -d "{\"username\":\"$1\",\"password\":\"$DEMO_PASSWORD\"}" | $PY -c "import sys,json;print(json.load(sys.stdin)['access_token'])"; }
DAN=$(login dan); ANA=$(login ana); EVA=$(login eva)
echo "== 1. Proprietarul ana vede doar locurile ei:"; curl -s localhost:8000/spots -H "Authorization: Bearer $ANA" | $PY -c "import sys,json;[print('  ',s['id'],s['state']) for s in json.load(sys.stdin)]"
echo "== 2. Șoferul dan deschide bariera pe rezervarea 1 (activă):"
R=$(curl -s -XPOST localhost:8000/reservations/1/open -H "Authorization: Bearer $DAN"); echo "  $R"; sleep 1
curl -s localhost:8000/commands -H "Authorization: Bearer $DAN" | $PY -c "import sys,json;[print('   cmd',c['cmd_id'][:8],c['status'],'latență ack',round(c['latency_ms'] or 0),'ms') for c in json.load(sys.stdin)]"
echo "== 3. Eva încearcă să deschidă rezervarea lui dan (trebuie refuzat):"
curl -s -o /dev/null -w "  HTTP %{http_code}\n" -XPOST localhost:8000/reservations/1/open -H "Authorization: Bearer $EVA"
echo "== 4. Fără token:"; curl -s -o /dev/null -w "  HTTP %{http_code}\n" -XPOST localhost:8000/reservations/1/open
echo "== 5. Suprapunere: eva rezervă același interval ca dan (trebuie 409):"
NOW=$(date -u +%FT%TZ); LATER=$(date -u -v+1H +%FT%TZ 2>/dev/null || date -u -d '+1 hour' +%FT%TZ)
curl -s -XPOST localhost:8000/reservations -H "Authorization: Bearer $EVA" -H "$H" -d "{\"listing_id\":1,\"start\":\"$NOW\",\"end\":\"$LATER\"}"; echo
echo "== 6. Statistici (latență, pierderi, ocupare):"; curl -s localhost:8000/stats -H "Authorization: Bearer $ANA" | $PY -m json.tool | head -30
echo; echo "Dashboard: http://localhost:8501 (ana / $DEMO_PASSWORD). Ctrl+C pentru oprire."; wait $RUN
