# Smart Parking Sharing

> **În scurt:** marketplace IoT pentru locuri de parcare private, cu senzori și barieră simulate, MQTT securizat (TLS, ACL),
> backend FastAPI cu JWT, dashboard Streamlit cu calendar de disponibilitate pe loc și predicție de ocupare.
> *Short description: a simulated IoT marketplace for renting private parking spots, with secure MQTT, a FastAPI backend,
> a Streamlit dashboard with a per-spot availability calendar, and occupancy forecasting.*

Proiect IoT (SBC): un **proprietar** își pune locul de parcare privat la închiriat când nu îl folosește, iar un
**șofer** îl rezervă. Bariera se deschide prin MQTT **doar dacă rezervarea e validă în momentul respectiv**.
Nu există hardware: senzorii și bariera sunt **simulate prin software** (date sintetice sau replay CSV).

Ce demonstrează proiectul: arhitectură distribuită pe noduri separate, comunicare prin mesaje (MQTT), măsurători
(latență, pierderi, QoS, scalabilitate), robustență (retry, idempotență, last will, reconectare), securitate
(TLS, parole, ACL, JWT cu roluri, rate limiting) și o componentă de date (predicție de ocupare).

> Documentație: [`docs/architecture.md`](docs/architecture.md) (decizii de design) ·
> [`docs/security.md`](docs/security.md) (threat model) · [`docs/report.md`](docs/report.md) (raport cu experimente).

## Arhitectură

```mermaid
flowchart LR
  S[Senzori virtuali<br/>spot_simulator] -- "status QoS1 retained" --> B((Broker MQTT<br/>Mosquitto / TLS 8883))
  B -- "cmd QoS1" --> G[Barieră virtuală<br/>gate_simulator]
  G -- "ack QoS1" --> B
  B -- "status, ack, simulator/state" --> BE[Backend FastAPI<br/>JWT, rezervări, retry]
  BE -- "cmd" --> B
  BE --- DB[(SQLite<br/>relațional)]
  BE -. "serie de timp" .-> IX[(InfluxDB)] --> GF[Grafana]
  ML[ml/ model ocupare] --> BE
  D[Dashboard Streamlit] -- "HTTP + JWT" --> BE
```

## Dashboard (Streamlit)
Temă deschisă/închisă (urmează sistemul; `.streamlit/config.toml`). Taburi în funcție de rol:
- **Parcare live**: locurile ca boxe pe asfalt (liber / ocupat / necunoscut, hașurat = senzor offline), metrici și ultimele comenzi.
- **Disponibilitate**: calendar pe fiecare loc (zile × ore, în sferturi de oră): liber, rezervat, rezervat de tine, nelistat, trecut.
  Formularul de rezervare de sub calendar permite alegerea zilei, a orei de început și a duratei în ore și minute, cu validare
  (interval trecut, în afara listării, suprapunere).
- **Bariera** (șofer): deschidere cu rezervarea activă, lista „Rezervările mele” și anulare.
- **Locurile mele** (proprietar): listare și predicția „când să-ți listezi locul”.

`GET /listings` întoarce și `busy`: intervalele deja rezervate pe loc, fără a expune cine a rezervat.

## Topicuri MQTT

| Topic | Publisher | Subscriber | QoS | Retained | Payload (JSON) |
|---|---|---|---|---|---|
| `parking/spot/{id}/status` | senzor | backend | 1 | **da** | `{spot_id, seq, ts, occupied}` |
| `parking/spot/{id}/cmd` | backend | barieră | 1 | nu | `{cmd_id, action:"open", ts, spot_id, reservation_id}` |
| `parking/spot/{id}/ack` | barieră | backend | 1 | nu | `{spot_id, cmd_id, ts, status: opened\|duplicate\|expired}` |
| `parking/simulator/state` | senzor (last will) | backend | 1 | **da** | `online` / `offline` |

`ts` = epoch UTC (secunde). `seq` crește la fiecare mesaj al unui senzor; golurile din `seq` dau mesajele pierdute.
`spot_id` respectă `^[A-Za-z0-9_-]{1,32}$`. Mosquitto aplică ACL pe rol (`mosquitto/acl.conf`).

## API (rezumat)
Autentificare JWT (`POST /auth/register`, `POST /auth/login`), două roluri:
**owner** (`POST /spots`, `POST /listings`, `GET /spots/{id}/forecast`; vede doar locurile lui) și
**driver** (`POST /reservations`, `DELETE /reservations/{id}`, `POST /reservations/{id}/open`; acționează doar pe
rezervările lui). `GET /stats`, `GET /commands`, `GET /health`. Documentația interactivă: `http://localhost:8000/docs`.
Conturile `owner` se creează doar cu cheia de provizionare (`X-Provisioning-Key`).

## Rulare

Cerințe: **Python 3.10+** (testat cu 3.12). Docker e opțional.

### Varianta A: Docker Compose (netestată pe mașina de dezvoltare, fără Docker)
```bash
python tools/gen_security.py          # generează secrets/ (certificate TLS, parole, chei)  — o singură dată
docker compose up --build
```
Dashboard: <http://localhost:8501> · API: <http://localhost:8000/docs> · Grafana: <http://localhost:3000> ·
Influx: <http://localhost:8086>. Utilizatorii demo (ana, bob = proprietari; dan, eva = șoferi) sunt creați de
serviciul `seed`; parola e în `secrets/demo.env`.

### Varianta B: fără Docker (testată pe macOS)
**Linux / macOS**
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
./run_all.sh                 # broker de dev (amqtt, anonim, 1883) + backend + simulatoare + dashboard
SECURE=1 ./run_all.sh        # la fel, dar cu TLS (8883) + parole + ACL
```
**Windows (PowerShell)** — scripturile `.ps1` nu au putut fi rulate pe Windows (proiect dezvoltat pe macOS)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\run_all.ps1                # sau: .\run_all.ps1 -Secure
```
`run_all.ps1` folosește brokerul de dev `amqtt`. Pentru Mosquitto real pe Windows folosește Docker Compose
(`mosquitto/mosquitto.conf` are căi de container, `/certs`, `/mosquitto/auth`).

### Antrenare model și teste
La prima pornire, `run_all` și `demo` antrenează modelul dacă lipsește (`ml.train --model-only`); imaginea Docker îl
antrenează la build. `make train` reface în plus și rezultatele evaluării.

```bash
make train                  # python -m ml.train  -> models/occupancy.joblib + experiments/results/ml_*
make test                   # pytest
make experiments            # toate experimentele (~30 min) -> experiments/results/*.csv, *.png
```
(Pe Windows: `python -m ml.train`, `python -m pytest`, `python -m experiments.run_experiments`.)

## Demo pas cu pas (4-5 minute)
1. `./demo.sh` (Windows: `.\demo.ps1`) — pornește tot, populează 5 locuri / 2 rezervări și rulează scenariul în terminal.
2. Deschide <http://localhost:8501>, autentifică-te ca **dan** (șofer): vezi locurile live (verde/roșu/gri „necunoscut”).
3. În tabul **Bariera** alege rezervarea activă și apasă „Deschide bariera”: în tabul **Parcare live**, la „Ultimele comenzi”, apare o comandă `acked` cu latența în ms.
4. Accesul refuzat se vede în terminalul demo-ului: eva încearcă rezervarea lui dan și primește **403**, iar cererea fără token primește **401** (`demo.ps1` arată doar 403). În dashboard fiecare șofer vede doar rezervările lui.
5. Autentifică-te ca **ana** (proprietar): vezi doar locurile ei și panoul „Când să-ți listezi locul?” (predicția de ocupare).
6. Oprește simulatorul de senzori (`kill -9`): în ≈0,1 s locurile devin **„necunoscute”**, nu „libere”, și nu mai pot fi rezervate.
7. Pornește bariera cu `python -m simulator.gate_simulator --fail 1.0` și deschide din nou: comanda se retrimite o dată, apoi devine `failed`.

## Experimente și rezultate
Detalii, tabele și grafice: [`docs/report.md`](docs/report.md). Datele brute sunt în `experiments/results/`.
Rezultatele provin din rulări reale pe **brokerul de dev amqtt** (nu Mosquitto), pe o singură mașină.

## Structura repo-ului
```
common.py            config + topicuri + client MQTT (reconectare cu backoff, TLS, credențiale din mediu)
simulator/           spot_simulator.py, gate_simulator.py
backend/             app.py (API + MQTT), logic.py (reguli), auth.py (JWT, rate limit), status.py, schemas.py, db.py, timeseries.py
dashboard/           dashboard.py (Streamlit)
ml/                  data.py, features.py, train.py, predictor.py
experiments/         run_experiments.py, lossy_proxy.py, lib.py, results/
tools/               gen_security.py, dev_broker.py, seed.py
mosquitto/ grafana/  configurații broker (TLS+ACL) și dashboard Grafana provizionat
tests/               pytest (reguli, validare, idempotență, autorizare, securitate broker, ML)
```

## Limitări cunoscute
- **Doar simulare**: fără senzori/bariere reale; latența actuatorului e un parametru, nu o măsurătoare.
- **Un singur broker și un singur proces backend**: fără scalare orizontală; starea live, contoarele de pierderi și
  rate limiter-ul sunt în memorie.
- **Netestat aici**: Docker Compose, Mosquitto real (TLS/ACL), InfluxDB/Grafana (fără Docker pe mașina de dezvoltare),
  scripturile PowerShell (fără Windows). TLS și politica de acces au fost verificate pe brokerul de dev `amqtt`, care nu respectă complet
  ACL-ul de citire pentru mesajele *retained* (vezi `docs/security.md`).
- **Experimentele rulează pe `amqtt`**, care are un comportament diferit de Mosquitto la reconectări repetate (vezi raportul).
- **ML pe date sintetice**: câștigul modelului față de baseline nu se generalizează automat la date reale.
- **Faza 3B (CNN pe imagini PKLot) și experimentul „edge vs cloud” nu au fost implementate.**

## Direcții viitoare
Mosquitto în cluster / bridge; identitate MQTT per senzor (ACL cu `%c`); date reale (PKLot, Melbourne) prin
`ml.train --csv`; detecție ocupat/liber din imagini (CNN pe un nod edge); plăți și notificări.
