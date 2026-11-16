# Arhitectură și decizii de design

## Componente (noduri separate, comunicare prin mesaje)

| Nod | Rol | Cod |
|---|---|---|
| Senzori virtuali | publică starea locurilor (`status`) | `simulator/spot_simulator.py` |
| Barieră virtuală | execută `cmd`, confirmă cu `ack` | `simulator/gate_simulator.py` |
| Broker MQTT | transport, retained, last will, ACL, TLS | Mosquitto (`mosquitto/`), `tools/dev_broker.py` (dev) |
| Backend | API REST (JWT), logica de rezervare, abonat MQTT, retry comenzi | `backend/` |
| Stocare relațională | utilizatori, locuri, listări, rezervări, comenzi | SQLite (WAL) |
| Stocare serie de timp | ocupare, latență, pierderi, venituri | InfluxDB (opțional) + Grafana |
| Dashboard | interfață pentru proprietar / șofer | `dashboard/dashboard.py` (Streamlit) |
| Modul ML | predicție de ocupare, sugestii de listare | `ml/` |

Sensorii și bariera nu vorbesc niciodată direct cu backend-ul prin HTTP: toată comunicarea dintre ei trece prin
broker. Backend-ul este singurul nod care emite comenzi și singurul care decide dacă o deschidere este permisă.

## De ce MQTT și nu HTTP?
- **Dispozitivele sunt clienți care inițiază conexiunea**, iar bariera trebuie să primească comenzi de la server.
  Cu HTTP ar fi nevoie de polling sau de un endpoint expus pe dispozitiv; cu MQTT bariera menține o conexiune
  de ieșire și primește comanda imediat (latență măsurată de ordinul milisecundelor, vezi experimentul 2).
- **Publish/subscribe decuplează nodurile**: se poate adăuga un al doilea consumator (de ex. Influx) fără să
  modificăm senzorii.
- **Overhead mic și QoS** integrat, potrivite pentru dispozitive limitate; HTTP ar cere logică proprie de retry.
- HTTP rămâne potrivit unde există cerere-răspuns cu utilizatori (API-ul pentru șofer/proprietar), deci îl folosim acolo.

## De ce QoS 1?
- `status` și `cmd`/`ack` folosesc QoS 1 (**cel puțin o dată**): mesajul e retransmis până la confirmare.
- QoS 0 pierde mesaje la căderea conexiunii (experimentul 1), iar pierderea unei comenzi `open` sau a unui `ack`
  ar însemna un șofer blocat la barieră.
- QoS 2 (exact o dată) costă un schimb în plus de pachete. Nu e necesar: duplicatele sunt tratate la aplicație
  prin **idempotență** (`cmd_id` unic; bariera ignoră un `cmd_id` deja executat; `record_ack` actualizează o singură dată).
  Duplicatele de `status` sunt detectate din `seq`.

## De ce retained pe `status`?
Un abonat nou (backend repornit, dashboard) primește imediat **ultima stare cunoscută** a fiecărui loc, fără să
aștepte următorul heartbeat. Mesajele retained nu contează la statisticile de latență (backend-ul le ignoră:
`recv - ts` ar fi fals), iar starea lor veche devine „necunoscut” prin verificarea vârstei (`STALE_AFTER_S`).
`cmd` **nu** e retained: o comandă `open` reținută s-ar putea reda la o reconectare, ceea ce este exact un replay.

## De ce last will?
Dacă simulatorul (sau un senzor real) cade fără să se închidă curat, brokerul publică în locul lui
`parking/simulator/state = offline` (retained). Backend-ul marchează locurile „necunoscute” imediat, nu abia după
expirarea heartbeat-ului. Experimentul 4b compară: `kill -9` (last will) vs. proces înghețat (doar heartbeat).
Un loc „necunoscut” **nu este niciodată afișat ca liber** și nu poate fi rezervat (fail-safe).

## Fail-safe pentru comenzi
1. Backend-ul publică `cmd` (QoS 1) cu `cmd_id` unic și `ts`, și o salvează `pending`.
2. Dacă `ack` nu vine în `ACK_TIMEOUT_S`, o retrimite **o dată, cu același `cmd_id`** (bariera nu redeschide).
3. Dacă nici după retry nu vine, comanda devine `failed` și este vizibilă în API (`/commands`, `/stats`) și în dashboard.
4. Bariera respinge comenzi mai vechi de `CMD_MAX_AGE_S` și `cmd_id` deja executate (protecție la replay).

## Date: SQLite + InfluxDB (justificare)
Datele relaționale (utilizatori, listări, rezervări) au nevoie de constrângeri și tranzacții: rezervările se
verifică și se inserează atomic (`BEGIN IMMEDIATE`). SQLite acoperă asta fără un serviciu în plus, cu WAL și o
conexiune per thread pentru concurența dintre thread-ul MQTT și cele FastAPI. Seria de timp a senzorilor
(ocupare, latență, pierderi) e un volum mare de puncte cu timestamp, interogate pe ferestre; pentru ea e
potrivit InfluxDB, citit de Grafana. Am ales **ambele** în loc să mutăm totul în Influx, ca să nu pierdem tranzacțiile.
Scrierea în Influx e opțională (`INFLUX_URL`) și asincronă: dacă Influx cade, backend-ul continuă.

## Timp
Toate momentele sunt **epoch UTC** în payload-uri și în baza de date; API-ul întoarce ISO 8601 UTC; conversia la
ora locală se face doar în dashboard. Protecția la replay presupune ceasuri sincronizate (NTP).

## Securitate
Vezi `docs/security.md` (threat model, ACL, TLS, JWT, rate limiting).

## Limitări de design
Un singur broker (punct unic de cădere), un singur proces backend (rate limiter și starea live sunt în memorie),
fără scalare orizontală. Contoarele de pierderi sunt în memorie (se pierd la repornirea backend-ului). Bariera
și senzorii sunt simulați; nu există hardware real, deci nu s-au măsurat întârzieri de actuator reale.
