## ML (split temporal, 3 repetări)

| model | horizon | MAE | Brier | Acuratete | LogLoss |
|---|---|---|---|---|---|
| baseline_mean_dow_hour | all | 0.328 ± 0.012 | 0.190 | 72.8% | 0.97 |
| baseline_mean_dow_hour | h1-3 | 0.328 ± 0.012 | 0.190 | 72.8% | 0.97 |
| baseline_mean_dow_hour | h13-24 | 0.328 ± 0.012 | 0.190 | 72.8% | 0.97 |
| baseline_mean_dow_hour | h4-12 | 0.329 ± 0.012 | 0.191 | 72.7% | 0.97 |
| hist_gradient_boosting | all | 0.332 ± 0.008 | 0.172 | 74.9% | 0.52 |
| hist_gradient_boosting | h1-3 | 0.314 ± 0.008 | 0.163 | 76.2% | 0.50 |
| hist_gradient_boosting | h13-24 | 0.335 ± 0.009 | 0.173 | 74.7% | 0.53 |
| hist_gradient_boosting | h4-12 | 0.335 ± 0.008 | 0.173 | 74.6% | 0.53 |
| persistence | all | 0.427 ± 0.002 | 0.427 | 57.3% | 5.90 |
| persistence | h1-3 | 0.284 ± 0.009 | 0.284 | 71.6% | 3.93 |
| persistence | h13-24 | 0.443 ± 0.004 | 0.443 | 55.7% | 6.13 |
| persistence | h4-12 | 0.455 ± 0.003 | 0.455 | 54.5% | 6.29 |

## Exp. 1: QoS 0 vs QoS 1 (medie pe 3 repetări; 150 mesaje/rulare)

| loss_pct | qos | livrate_pct | duplicate | p50_ms | p95_ms | backend_lost | proxy_dropped |
|---|---|---|---|---|---|---|---|
| 0.0 | 0.0 | 100.0 | 0.0 | 4.0 | 5.6 | 0.0 | 0.0 |
| 0.0 | 1.0 | 100.0 | 0.0 | 4.6 | 7.1 | 0.0 | 0.0 |
| 5.0 | 0.0 | 54.9 | 0.0 | 3.8 | 5.6 | 49.3 | 8.3 |
| 5.0 | 1.0 | 100.0 | 1.0 | 5.2 | 86.5 | 0.0 | 6.0 |
| 20.0 | 0.0 | 22.9 | 0.0 | 3.1 | 4.6 | 38.0 | 13.3 |
| 20.0 | 1.0 | 6.9 | 297.3 | 16846.1 | 17665.5 | 1.3 | 625.3 |
| 40.0 | 0.0 | 10.7 | 0.0 | 2.5 | 3.6 | 7.0 | 15.0 |
| 40.0 | 1.0 | 2.2 | 321.3 | 83.4 | 1007.2 | 4.7 | 619.0 |

## Exp. 2: latență

| metric | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| senzor→backend (status, QoS1) | 1300 | 4.32 | 4.39 | 6.06 | 6.99 | 7.39 |
| comandă→ack (open, QoS1) | 1000 | 1.62 | 1.69 | 2.03 | 2.29 | 3.08 |

## Exp. 3: scalabilitate

| spots | period_s | offered_msg_s | throughput_msg_s | delivery_rate | lat_p50_ms | lat_p95_ms | lat_p99_ms | broker_cpu_pct | backend_cpu_pct | broker_rss_mb | backend_rss_mb | p95_over_500ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 1.00 | 10.00 | 10.00 | 1.00 | 4.45 | 6.21 | 7.17 | 0.54 | 0.20 | 35.29 | 226.07 | False |
| 100 | 1.00 | 100.00 | 100.00 | 1.00 | 23.15 | 32.89 | 60.41 | 3.03 | 0.51 | 36.24 | 226.25 | False |
| 500 | 1.00 | 500.00 | 500.00 | 1.00 | 72.30 | 97.31 | 100.70 | 8.30 | 1.14 | 36.68 | 226.61 | False |
| 1000 | 1.00 | 1000.00 | 1000.00 | 1.00 | 118.47 | 166.26 | 171.56 | 13.89 | 2.07 | 37.55 | 227.21 | False |
| 1000 | 0.50 | 2000.00 | 2000.00 | 1.00 | 119.33 | 168.76 | 1314.48 | 28.29 | 4.09 | 37.55 | 228.16 | False |
| 1000 | 0.25 | 4000.00 | 3977.00 | 0.99 | 136.60 | 758.94 | 895.87 | 64.66 | 9.67 | 40.01 | 228.61 | True |

## Exp. 4a: broker oprit 10 s

| qos | pierdute | trimise_est | pana_s | necunoscut_dupa_s | recuperare_dupa_repornire_s |
|---|---|---|---|---|---|
| 0.0 | 150.0 | 315.0 | 10.0 | 5.7 | 5.3 |
| 1.0 | 0.0 | 313.3 | 10.0 | 5.7 | 5.3 |

## Exp. 4b: simulator oprit

| mode | mean | std | min | max |
|---|---|---|---|---|
| SIGSTOP (tăcere, fără last will) | 5.09 | 0.02 | 5.08 | 5.11 |
| SIGTERM (oprire curată) | 0.05 | 0.04 | 0.02 | 0.10 |
| kill -9 (last will) | 0.04 | 0.06 | 0.00 | 0.11 |

## Exp. 5: actuator defect (--fail 0.3)

| repeat | commands | acked_first_try | acked_after_retry | failed | pending |
|---|---|---|---|---|---|
| 0 | 100 | 80 | 15 | 5 | 0 |
| 1 | 100 | 75 | 15 | 10 | 0 |
| 2 | 100 | 71 | 22 | 7 | 0 |

Total 300 comenzi: 75.3% la prima încercare, 17.3% după retry, 7.3% failed.
