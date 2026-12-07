# Smart Parking Sharing — raport de proiect

> Toate valorile numerice din acest raport provin din rulări reale, salvate în `experiments/results/`
> (CSV + PNG; tabelele sunt generate de `python -m experiments.make_tables`). Ce nu a fost implementat sau testat
> este indicat explicit în secțiunea 7.

## 1. Introducere
Un loc de parcare privat rămâne adesea gol cât timp proprietarul lipsește. „Smart Parking Sharing” permite
proprietarului să îl listeze pentru intervale de timp, iar un șofer să îl rezerve; bariera se deschide printr-un
mesaj MQTT **doar dacă există o rezervare activă în acel moment**. Lucrarea tratează sistemul ca pe un proiect IoT:
noduri separate (senzori, barieră, broker, backend, dashboard), comunicare prin mesaje, măsurători de latență,
pierderi și scalabilitate, robustețe la defecte și securitate. Nu există hardware: senzorii și bariera sunt simulate.

## 2. Stare a artei (pe scurt)
- **MQTT** (OASIS, v3.1.1) este un protocol publish/subscribe ușor, cu trei niveluri de QoS, mesaje *retained* și
  *last will*; este standardul de facto pentru dispozitive IoT cu resurse limitate. Mosquitto este o implementare
  de referință.
- **Parcări inteligente**: soluțiile folosesc fie senzori de ocupare, fie viziune artificială; setul de date PKLot
  (Almeida et al., 2015) este o referință pentru clasificarea ocupat/liber din imagini, iar „Melbourne On-street Parking
  Sensor Data” oferă istoric de ocupare. În acest proiect nu s-au folosit aceste seturi (date sintetice).
- **Autentificare API**: JSON Web Tokens (RFC 7519). **Predicție**: modele de tip gradient boosting (implementarea
  `HistGradientBoostingClassifier` din scikit-learn).

## 3. Arhitectură
Vezi diagrama și tabelul de topicuri din `README.md`, și deciziile în `docs/architecture.md`. Pe scurt:
senzorii publică `parking/spot/{id}/status` (QoS 1, retained); backend-ul validează mesajele (pydantic), detectează
pierderile din `seq`, ține starea live și emite comenzi `cmd` (QoS 1) către barieră; bariera răspunde cu `ack`.
Datele relaționale stau în SQLite (WAL), seria de timp se poate scrie în InfluxDB (opțional, Grafana provizionat).
Dashboard-ul Streamlit este un client HTTP al API-ului.

## 4. Implementare (ce există în cod)
- **Rezervări**: verificare și inserare atomice (`BEGIN IMMEDIATE`); suprapunerile și rezervările în afara intervalului
  listat sunt refuzate; deschiderea cere rezervare activă, a șoferului autentificat, în intervalul ei.
- **Fail-safe**: dacă `ack` nu vine în `ACK_TIMEOUT_S`, comanda se retrimite o dată cu același `cmd_id`, apoi devine
  `failed`; bariera ignoră `cmd_id` deja executate și comenzi mai vechi de `CMD_MAX_AGE_S`. Un loc cu senzor tăcut
  este „necunoscut” (nu „liber”) și nu poate fi rezervat.
- **Securitate**: Mosquitto cu TLS (8883), parole, ACL per rol; JWT cu roluri owner/driver; parole PBKDF2;
  rate limiting pe `/open`; vezi `docs/security.md`.
- **ML**: baseline (media pe loc/zi/oră) vs. gradient boosting, evaluate cu split temporal.
- **Testare**: 37+ teste `pytest` (reguli de rezervare, validare, `seq`, idempotență, autorizare, securitate broker, ML).

## 5. Experimente

**Setup comun.** Toate nodurile rulează ca procese reale pe aceeași mașină (macOS, Python 3.12), pe porturi
dedicate. Brokerul este **`amqtt` (broker de dezvoltare), nu Mosquitto** (Docker/Mosquitto nu erau disponibili);
rezultatele privind broker-ul (CPU, RAM, comportament la reconectare) se referă la `amqtt`. Fără TLS în experimente.
Clientul de măsură (`Recorder`) este un abonat independent care înregistrează fiecare livrare.

### 5.1 QoS 0 vs QoS 1 la pierdere de pachete
**Obiectiv.** Efectul QoS asupra mesajelor pierdute, duplicate și latenței pe o legătură defectă.

**Setup.** Parametrul `--loss` din simulator aruncă mesajul *înainte* de publicare, deci QoS nu poate acționa asupra lui
și nu poate diferenția cele două moduri. Am construit de aceea `experiments/lossy_proxy.py`, un proxy TCP conștient de
MQTT: fiecare pachet PUBLISH client→broker este, cu probabilitatea `p`, aruncat, iar conexiunea este închisă (singurul
mod în care MQTT 3.1.1 pierde mesaje pe un link). 10 locuri × 15 runde = 150 de mesaje pe rulare, 3 repetări, QoS 0 și 1,
`p` ∈ {0, 5, 20, 40}%, fereastră de 1 mesaj în zbor, fără topicul de stare al simulatorului. „Livrat” = mesaje unice
primite de abonatul independent.

| pierdere PUBLISH (%) | QoS | livrate (%) | duplicate (medie) | latență p50 (ms) | latență p95 (ms) | pierderi detectate din `seq` de backend | pachete aruncate de proxy |
|---|---|---|---|---|---|---|---|
| 0 | 0 | 100.0 | 0.0 | 4.0 | 5.6 | 0.0 | 0.0 |
| 0 | 1 | 100.0 | 0.0 | 4.6 | 7.1 | 0.0 | 0.0 |
| 5 | 0 | 54.9 | 0.0 | 3.8 | 5.6 | 49.3 | 8.3 |
| 5 | 1 | 100.0 | 1.0 | 5.2 | 86.5 | 0.0 | 6.0 |
| 20 | 0 | 22.9 | 0.0 | 3.1 | 4.6 | 38.0 | 13.3 |
| 20 | 1 | 6.9 | 297.3 | 16846.1 | 17665.5 | 1.3 | 625.3 |
| 40 | 0 | 10.7 | 0.0 | 2.5 | 3.6 | 7.0 | 15.0 |
| 40 | 1 | 2.2 | 321.3 | 83.4 | 1007.2 | 4.7 | 619.0 |

![QoS](../experiments/results/exp1_qos_loss.png)

**Rezultat.**
- **QoS 0** pierde mult mai mult decât `p`: la 5% doar 54,9% din mesaje ajung. Explicația (din mecanism, nemăsurată separat):
  un defect rupe conexiunea, iar mesajele publicate cât clientul se reconectează sunt aruncate de client, deci pierderea e în rafale.
- **QoS 1 la 0% și 5%** livrează 100% din mesaje, cu prețul latenței (p95 86,5 ms față de 5,6 ms) și al ~1 duplicat/rulare.
- **QoS 1 la 20% și 40% nu este interpretabil ca rezultat despre QoS**: în cele 6 rulări ajung cel mult 17 din 150 de
  mesaje unice (în medie 6,9% / 2,2%), cu 46–613 duplicate pe rulare. Latența celor livrate variază mult de la o rulare la
  alta (p95 între 59 ms și ~51 s; ~51 s apare într-o singură rulare, la 20%), deci mediile de latență din tabel pentru
  aceste două rânduri nu sunt reprezentative. Logul local al brokerului (nepăstrat în `results/`) conține
  `ProtocolHandlerError: Packet handling was cancelled`. Ipoteza, neconfirmată: **brokerul `amqtt` blochează sesiunea
  clientului după resetări repetate**; nu pot afirma că Mosquitto s-ar comporta la fel sau diferit. Rerularea pe Mosquitto
  este necesară (`python -m experiments.run_experiments --only 1 --broker mosquitto`; opțiune implementată, **netestată**).
- Backend-ul detectează din `seq` doar o parte din pierderi (de ex. 49,3 din ~67,7 la QoS 0, 5%): un gol se vede doar între
  două mesaje primite; pierderile de la începutul sau sfârșitul seriei nu lasă urmă.

**Concluzie.** Pe link-uri care cad, QoS 1 elimină pierderile la rate mici (5%) cu cost de latență și duplicate, ceea ce
justifică folosirea lui pentru `cmd`/`ack` și impune idempotență. Comportamentul la rate mari de defect nu a putut fi
stabilit pe brokerul disponibil.

### 5.2 Latență end-to-end
**Obiectiv.** Latența senzor→backend și comandă→ack, pe 1000+ mesaje. **Setup.** Broker + backend + barieră
(`--delay 0`, deci fără timp de actuator) + simulator; 1300 de mesaje `status` (QoS 1) și 1000 de comenzi `open` prin API (JWT).

| metric | n | medie (ms) | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| senzor→backend (`status`, QoS 1) | 1300 | 4.32 | 4.39 | 6.06 | 6.99 | 7.39 |
| comandă→ack (`open`, QoS 1) | 1000 | 1.62 | 1.69 | 2.03 | 2.29 | 3.08 |

![latență](../experiments/results/exp2_latency.png)

**Concluzie.** Pe aceeași mașină, fără rețea reală, latențele sunt de ordinul milisecundelor (p99 ≤ 7 ms); valorile
reflectă costul software, nu o rețea reală. Toate cele 1000 de comenzi au fost confirmate.

### 5.3 Scalabilitate
**Obiectiv.** Throughput, CPU/RAM și punctul în care p95 depășește 500 ms. **Setup.** 10–1000 de locuri, câte un mesaj/s
(QoS 1); apoi 1000 de locuri la 0,5 s și 0,25 s pentru a căuta pragul. Câte 20 s pe configurație, CPU/RAM prin `psutil`
(un nucleu = 100%); simulatorul, brokerul, backend-ul și clientul de măsură rulează pe aceeași mașină.

| locuri | perioadă (s) | oferit (msg/s) | livrat (msg/s) | livrate (%) | p50 (ms) | p95 (ms) | p99 (ms) | CPU broker (%) | CPU backend (%) | RSS broker (MB) | RSS backend (MB) | p95 > 500 ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 1.00 | 10 | 10 | 100 | 4.5 | 6.2 | 7.2 | 0.5 | 0.2 | 35.3 | 226.1 | nu |
| 100 | 1.00 | 100 | 100 | 100 | 23.1 | 32.9 | 60.4 | 3.0 | 0.5 | 36.2 | 226.2 | nu |
| 500 | 1.00 | 500 | 500 | 100 | 72.3 | 97.3 | 100.7 | 8.3 | 1.1 | 36.7 | 226.6 | nu |
| 1000 | 1.00 | 1000 | 1000 | 100 | 118.5 | 166.3 | 171.6 | 13.9 | 2.1 | 37.6 | 227.2 | nu |
| 1000 | 0.50 | 2000 | 2000 | 100 | 119.3 | 168.8 | 1314.5 | 28.3 | 4.1 | 37.6 | 228.2 | nu |
| 1000 | 0.25 | 4000 | 3977 | 99.4 | 136.6 | 758.9 | 895.9 | 64.7 | 9.7 | 40.0 | 228.6 | **da** |

![scalabilitate](../experiments/results/exp3_scalability.png)

**Concluzie.** Pe `amqtt`, cele 1000 de locuri la 1 mesaj/s (1000 msg/s) au p95 = 166 ms; p95 depășește 500 ms abia la
≈4000 msg/s oferit (759 ms), unde CPU-ul brokerului ajunge la ~65% dintr-un nucleu. La 2000 msg/s doar p99 (1315 ms) trece
de prag. Latența include timpul de coadă din simulator (fereastră de 100 de mesaje), deci măsoară sistemul întreg, nu
doar brokerul. Memoria rămâne practic constantă. Rezultatul nu se transferă la Mosquitto.

### 5.4 Robustețe
**a) Broker oprit 10 s și repornit** (5 locuri, 10 msg/s, 3 repetări per QoS; rulările în care pana nu a durat 10 ± 1 s ar fi
fost aruncate — într-o primă rulare două astfel de cazuri au avut pana de 55 s și 100 s; cauza nu a fost identificată (harness-ul a fost blocat, probabil suspendat de sistem), iar rulările au fost repetate).

| QoS | mesaje pierdute (goluri în `seq`) | mesaje trimise (est.) | pana (s) | locuri „necunoscute” după (s) | recuperare după repornire (s) |
|---|---|---|---|---|---|
| 0 | 150.0 | 315.0 | 10.0 | 5.7 | 5.3 |
| 1 | 0.0 | 313.3 | 10.0 | 5.7 | 5.3 |

![pana](../experiments/results/exp4a_broker_outage.png)

QoS 0 pierde toate mesajele din pană și din intervalul de reconectare (150), QoS 1 niciunul (clientul le păstrează în coadă și le
retrimite). Dashboard-ul/API-ul arată locurile „necunoscute” după 5,7 s (nu „libere”) și revin la normal la 5,3 s după repornirea
brokerului; această întârziere este backoff-ul exponențial al clientului MQTT (1 s, 2 s, 4 s, …).

**b) Simulator oprit** (5 locuri, heartbeat 2 s, `STALE_AFTER_S` = 6 s, 3 repetări).

| mod de oprire | detecție medie (s) | std | min | max |
|---|---|---|---|---|
| `kill -9` (last will) | 0.04 | 0.06 | 0.00 | 0.11 |
| SIGTERM (oprire curată) | 0.05 | 0.04 | 0.02 | 0.10 |
| SIGSTOP (proces înghețat, fără last will) | 5.09 | 0.02 | 5.08 | 5.11 |

![oprire](../experiments/results/exp4b_simulator_stop.png)

**Concluzie.** Last will aduce detecția la ~0,1 s; fără el, doar lipsa heartbeat-ului (≈ `STALE_AFTER_S` minus vârsta ultimului
mesaj) marchează locurile „necunoscute”, în ≈5,1 s. Fail-safe-ul funcționează în ambele cazuri. (Prima rulare a 4b avea o eroare
în harness: rândul SIGTERM trimitea de fapt SIGSTOP; a fost corectată și rulată din nou.)

### 5.5 Actuator defect (`--fail 0.3`)
**Setup.** `ACK_TIMEOUT_S` = 1 s, 2 încercări, 3 × 100 de comenzi, seed-uri 0–2. Dacă fiecare încercare eșuează independent cu
p = 0,3, teoria dă 70% / 21% / 9% (prima încercare / după retry / `failed`).

| repetare | comenzi | la prima încercare | după retry | failed | în așteptare |
|---|---|---|---|---|---|
| 0 | 100 | 80 | 15 | 5 | 0 |
| 1 | 100 | 75 | 15 | 10 | 0 |
| 2 | 100 | 71 | 22 | 7 | 0 |

Total 300 comenzi: 75,3% la prima încercare, 17,3% după retry, **7,3% `failed`**.

![actuator](../experiments/results/exp5_actuator_fail.png)

**Concluzie.** Fiecare comandă ajunge fie confirmată, fie `failed` (niciuna rămasă „pending”), deci eșecul e vizibil în API și
dashboard. Rata de eșec măsurată (7,3%) este sub cea teoretică (9%) pentru că generatoarele pseudo-aleatoare cu seed-urile 0–2 dau
sub 30% eșecuri la prima încercare (24,7% observat); cu 300 de comenzi diferența este în limitele variației.

### 5.6 Edge vs cloud
**Nu a fost realizat.** Depinde de Faza 3B (detecție din imagini cu CNN), care nu a fost implementată.

## 6. Predicție de ocupare (Faza 3A)
**Date.** Istoric sintetic (20 de locuri × 56 de zile, ocupare orară) generat din trei profiluri (birouri, rezidențial, mixt)
cu persistență și zile atipice; funcționează și cu CSV (`ml.train --csv`), dar **nu s-au folosit date reale**.
**Setup.** Origine t, orizont h = 1..24 h; features cunoscute la t (ocupare curentă, media ultimelor 6 h, aceeași oră cu 24 h / 168 h
în urmă) și calendarul țintei; un test automat verifică lipsa scurgerilor din viitor. Split temporal 80/20; 3 repetări (seed-uri diferite
ale datelor); baseline = media pe (loc, zi, oră) calculată doar pe antrenare; plus persistența.

| model | MAE | Brier | acuratețe | log-loss |
|---|---|---|---|---|
| media (loc, zi, oră) | 0.328 ± 0.012 | 0.190 | 72.8% | 0.97 |
| persistență | 0.427 ± 0.002 | 0.427 | 57.3% | 5.90 |
| gradient boosting | 0.332 ± 0.008 | 0.172 | 74.9% | 0.52 |

Pe orizont scurt (1–3 h): persistență MAE 0,284 / acuratețe 71,6%; gradient boosting MAE 0,314 / acuratețe 76,2%.

![ml](../experiments/results/ml_occupancy_comparison.png)

**Concluzie.** Gradient boosting câștigă la Brier, acuratețe și log-loss (+2,1 puncte procentuale acuratețe față de baseline), dar **nu la MAE**
(0,332 vs 0,328): MAE pe probabilități favorizează predicțiile „dure” 0/1 și nu e o metrică potrivită pentru probabilități calibrate, de aceea am
raportat și Brier/log-loss. Câștigul este modest și se măsoară pe date generate de un proces scris de noi; **nu dovedește** performanță pe date reale.
Modelul alimentează `GET /spots/{id}/forecast` și panoul „Când să-ți listezi locul?” din dashboard.

## 7. Concluzii și limitări
**Rezumat.** Sistemul oferă fluxul complet listare → rezervare → deschidere → ack, cu latențe de ordinul milisecundelor pe o singură
mașină, fail-safe (retry, `failed`, „necunoscut”), securitate pe mai multe straturi și o predicție de ocupare.

**Limitări (importante pentru interpretare).**
- Experimentele au rulat pe brokerul `amqtt`, nu pe Mosquitto, pe o singură mașină, fără rețea reală; rezultatele QoS 1 la ≥ 20% pierdere nu sunt interpretabile (probabil blocaj în broker).
- Docker Compose, Mosquitto (TLS/ACL), InfluxDB/Grafana și scripturile PowerShell **nu au fost rulate**; politica de acces și TLS au fost verificate pe `amqtt`, care nu respectă complet ACL-ul de citire pentru mesajele *retained* (`docs/security.md`).
- Date sintetice pentru ML; Faza 3B și experimentul „edge vs cloud” **nu au fost implementate**.
- Un singur broker și un singur proces backend; contoare și rate limiter în memorie.

## Bibliografie
1. OASIS, *MQTT Version 3.1.1*, OASIS Standard, 2014.
2. Eclipse Mosquitto — <https://mosquitto.org> (documentație).
3. P. R. L. de Almeida, L. S. Oliveira, A. S. Britto Jr., E. J. Silva Jr., A. L. Koerich, „PKLot – A robust dataset for parking lot classification”, *Expert Systems with Applications*, 42(11), 2015.
4. M. Jones, J. Bradley, N. Sakimura, *JSON Web Token (JWT)*, RFC 7519, 2015.
5. F. Pedregosa et al., „Scikit-learn: Machine Learning in Python”, *JMLR* 12, 2011.
6. FastAPI — <https://fastapi.tiangolo.com>; paho-mqtt — <https://eclipse.dev/paho/>.
