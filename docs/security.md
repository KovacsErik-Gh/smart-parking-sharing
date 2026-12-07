# Securitate și threat model

## Ce protejăm
Bariera trebuie să se deschidă **doar** pentru șoferul cu rezervare validă în acel moment, iar starea
locurilor nu trebuie falsificată. Sistemul e simulat (fără hardware), deci analiza privește protocolul
și software-ul, nu securitatea fizică a unei bariere.

## Atacuri și contramăsuri

| Atac | Contramăsură implementată | Verificat prin |
|---|---|---|
| **Spoofing de senzor** (cineva publică `status` fals) | Broker fără anonimi; ACL: doar rolul `sensor` scrie pe `+/status`. Backend-ul validează payload-ul (pydantic) și `spot_id` din payload = cel din topic. | `tests/test_mqtt_security.py::test_acl_roles` (bariera nu poate falsifica status) |
| **Comandă `open` falsificată** | Doar `backend` scrie pe `+/cmd`; senzorul nu poate nici publica, nici asculta pe `cmd`. | `test_acl_roles`, `test_sensor_cannot_subscribe_to_commands` |
| **Replay de comenzi `open`** | Fiecare comandă are `cmd_id` unic + `ts`. Bariera respinge comenzi mai vechi de `CMD_MAX_AGE_S` (10 s) și `cmd_id` deja executate. Retry-ul backend-ului refolosește același `cmd_id` => nu deschide de două ori. | `tests/test_phase1.py::test_gate_idempotent_and_replay` |
| **Interceptare / modificare trafic** | TLS 1.2+ pe 8883 (certificat self-signed generat reproductibil de `tools/gen_security.py`); clienții verifică CA-ul și hostname-ul. Niciun listener în clar. | `test_plaintext_refused` |
| **Conectare anonimă / parolă greșită** | `allow_anonymous false`, parole hash-uite (Mosquitto: `mosquitto_passwd`; dev: argon2), generate aleator. | `test_anonymous_refused`, `test_wrong_password_refused` |
| **Rezervare frauduloasă** (alt șofer deschide / anulează rezervarea mea) | JWT cu roluri `owner`/`driver`; identitatea vine din token, nu din body. Verificări de proprietate obligatorii în logica de business. Comenzile altora răspund 404. | `tests/test_api_auth.py` |
| **Suprapunere / rezervare în afara intervalului** | Verificare + inserare atomice (`BEGIN IMMEDIATE`). | `test_phase0.py`, `test_api_auth.py::test_overlap_*` |
| **Rezervare pe un loc cu senzor mort** | Starea e „necunoscut" (nu „liber") și locul nu poate fi rezervat. | `test_offline_sensor_blocks_reservation` |
| **Forțare brută a `/open` / DoS aplicativ** | Rate limit pe utilizator (implicit 5 cereri / 10 s => 429). | `test_open_rate_limit` |
| **Token furat / falsificat** | HS256 cu secret aleator din mediu, `exp` obligatoriu (1 h), `alg=none` și rol necunoscut respinse. | `test_bad_tokens_rejected` |
| **Injecție în serie de timp / topicuri** | `spot_id` validat cu `^[A-Za-z0-9_-]{1,32}$` peste tot; tag-urile line protocol sunt escapate. | `test_invalid_spot_id_rejected` |
| **DoS pe broker** | Parțial: `max_connections`, `message_size_limit`, `max_queued_messages` în Mosquitto; doar identități autentificate publică. | doar configurare (netestat) |

## Secrete
`secrets/` (certificate, chei private, parole MQTT, token Influx, `JWT_SECRET`) este în `.gitignore` și se
generează local cu `python tools/gen_security.py`. În Docker Compose, porturile sunt legate la `127.0.0.1`.

## Limitări cunoscute (nu sunt rezolvate)
- Parola demo (`DEMO_PASSWORD`) e generată aleator în `secrets/demo.env`; `seed.py` refuză să ruleze fără ea.
- Șoferii se pot înregistra liber; conturile `owner` cer `X-Provisioning-Key` (`PROVISIONING_KEY`). Fără verificare de e-mail.
- Un singur utilizator MQTT per rol: un senzor compromis poate publica pentru orice loc (nu legăm identitatea
  de `spot_id`; o îmbunătățire ar fi ACL cu `%u`/`%c` și un client per senzor).
- Rate limiter-ul e în memorie (un singur proces backend). JWT nu se poate revoca înainte de expirare.
- Brokerul Mosquitto și compose-ul cu TLS nu au putut fi rulate pe mașina de dezvoltare (fără Docker); politica
  de acces a fost verificată doar **parțial**, pe brokerul de dev `amqtt`, cu aceeași ACL.
- **ACL-ul de citire nu e respectat complet de `amqtt`**: la un `subscribe`, un cont autentificat (verificat cu
  `gate` și `sensor`) primește și mesajele *retained* de pe topicurile la care este abonat backend-ul (`status`,
  starea simulatorului), deși rolul lui nu are drept de citire. Mesajele live nu au fost livrate în testul făcut.
  Testele automate nu acoperă acest caz. Comportamentul Mosquitto nu a fost testat.
- Ceasurile nodurilor trebuie sincronizate (NTP) pentru protecția la replay bazată pe `ts`.
- Tokenul InfluxDB folosit de backend și Grafana este tokenul de admin al organizației (nu l-am putut restrânge la
  write-only / read-only fără un Influx pornit). Pentru producție: tokenuri separate cu drepturi minime.
- Secretele sunt distribuite per serviciu (`secrets/mqtt_<rol>.env`, `app.env` doar backend etc.), dar sunt
  fișiere în clar pe disc; pentru producție s-ar folosi Docker secrets / un vault.
