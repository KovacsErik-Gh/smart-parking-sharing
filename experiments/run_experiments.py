"""Rulează automat experimentele și salvează CSV + PNG în experiments/results/.

    python -m experiments.run_experiments              # toate (aprox. 25-30 min)
    python -m experiments.run_experiments --only 1,5   # doar unele
    python -m experiments.run_experiments --quick      # versiune scurtă (smoke test, rezultate NEreprezentative)

Toate nodurile rulează ca procese reale pe aceeași mașină, pe porturi dedicate; brokerul implicit este
`amqtt` (dev). `--broker mosquitto` folosește un `mosquitto` din PATH (netestat). Scenariul 6 (edge vs cloud)
depinde de Faza 3B (CNN) și NU este implementat.
"""
from __future__ import annotations

import argparse
import json
import signal
import sqlite3
import statistics as st
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests

from experiments.lib import (API, API_PORT, PROXY_PORT, Api, Procs, ProxyRunner, Recorder, Sampler, lat_stats, pct)

RESULTS = Path(__file__).parent / "results"
WORK = Path(__file__).parent / "work"          # loguri și baze de date temporare (ignorat de git)
# Paletă validată (scripts/validate_palette.js): albastru, portocaliu, aqua pe suprafață deschisă
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
C = {"blue": "#2a78d6", "orange": "#eb6834", "aqua": "#1baf7a"}
BROKER = "amqtt"


def style(ax, title: str, xlabel: str, ylabel: str) -> None:
    ax.set_facecolor(SURFACE)
    ax.set_title(title, fontsize=10, color=INK, loc="left")
    ax.set_xlabel(xlabel, fontsize=9, color=INK2); ax.set_ylabel(ylabel, fontsize=9, color=INK2)
    ax.grid(axis="y", color=GRID, linewidth=0.8); ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK2, labelsize=8)


def figure(n: int, w: float = 5.0, h: float = 3.8):
    fig, axes = plt.subplots(1, n, figsize=(w * n, h), facecolor=SURFACE)
    return fig, (axes if n > 1 else [axes])


def save(fig, name: str) -> None:
    fig.tight_layout(); fig.savefig(RESULTS / name, dpi=140, facecolor=SURFACE); plt.close(fig)
    print(f"  -> {RESULTS / name}")


def mean_std(df: pd.DataFrame, by: list[str], col: str) -> pd.DataFrame:
    return df.groupby(by)[col].agg(["mean", "std"]).fillna(0).reset_index()


def wait_proc(p, timeout: float) -> None:
    try:
        p.wait(timeout)
    except Exception:
        p.kill()


# ----------------------------------------------------------------------------------------------------------
# 1. QoS 0 vs QoS 1 pe o legătură defectă
# ----------------------------------------------------------------------------------------------------------
def exp1(quick: bool) -> None:
    print("[1] QoS 0 vs QoS 1 la pierdere de pachete")
    losses = [0, 0.05, 0.2, 0.4] if not quick else [0, 0.2]
    reps, rounds, spots = (3, 15, 10) if not quick else (1, 6, 5)
    rows = []
    for rep in range(reps):
        for loss in losses:
            for qos in (0, 1):
                with Procs(WORK / "exp1", BROKER) as P:
                    P.start_broker(); P.start_backend()
                    api = Api(); api.user("drv", "driver")
                    rec = Recorder("R")
                    proxy = ProxyRunner(loss, seed=1000 * rep + int(loss * 100) + qos)
                    t0 = time.time()
                    sim = P.start_sim("sim", "--spots", spots, "--period", 0.5, "--count", rounds, "--qos", qos,
                                      "--max-inflight", 1, "--no-sim-state", "--prefix", "R", "--drain-timeout", 45, "--seed", rep,
                                      MQTT_PORT=PROXY_PORT, MQTT_RECONNECT_MIN_S=0.05)
                    wait_proc(sim, 120); time.sleep(2)
                    runtime = time.time() - t0
                    d = rec.snapshot(); rec.close()
                    stats = api.call("GET", "/stats", "drv").json()["messages"]
                    first: dict[tuple, float] = {}
                    for s, q, ts, rv in d:
                        first.setdefault((s, q), (rv - ts) * 1000)
                    sent = spots * rounds
                    lat = lat_stats(list(first.values()))
                    row = dict(repeat=rep, loss_pct=loss * 100, qos=qos, sent=sent, delivered_unique=len(first),
                               duplicates=len(d) - len(first), true_loss_rate=1 - len(first) / sent,
                               backend_received=stats["received"], backend_lost_detected=stats["lost"],
                               backend_duplicates=stats["duplicates"], proxy_dropped=proxy.proxy.dropped,
                               lat_mean_ms=lat["mean"], lat_p50_ms=lat["p50"], lat_p95_ms=lat["p95"],
                               lat_p99_ms=lat["p99"], runtime_s=runtime)
                    rows.append(row); proxy.close()
                    print(f"  rep{rep} loss={loss:.0%} qos={qos}: livrate {len(first)}/{sent}, dup={row['duplicates']}, "
                          f"p95={lat['p95']:.0f}ms, aruncate={row['proxy_dropped']}")
    df = pd.DataFrame(rows); df.to_csv(RESULTS / "exp1_qos_loss.csv", index=False)
    plot_exp1(df)


def plot_exp1(df: pd.DataFrame) -> None:
    fig, ax = figure(3, 4.6)
    for qos, color, marker in ((0, C["orange"], "o"), (1, C["blue"], "s")):
        for a, col, scale in zip(ax, ["true_loss_rate", "duplicates", "lat_p95_ms"], [100, 1, 1]):
            g = mean_std(df[df.qos == qos], ["loss_pct"], col)
            a.errorbar(g["loss_pct"], g["mean"] * scale, yerr=g["std"] * scale, color=color, marker=marker, capsize=3,
                       label=f"QoS {qos}", linewidth=1.6, markersize=6)
    style(ax[0], "Mesaje pierdute (nelivrate la abonat)", "Pierdere de pachete PUBLISH (%)", "Mesaje nelivrate (%)")
    style(ax[1], "Mesaje duplicate livrate", "Pierdere de pachete PUBLISH (%)", "Duplicate (nr. mesaje)")
    style(ax[2], "Latență senzor → abonat, p95", "Pierdere de pachete PUBLISH (%)", "Latență p95 (ms, scară log)")
    ax[2].set_yscale("log")
    for a in ax:
        a.axvspan(12, 45, color=GRID, alpha=0.55, zorder=0)
        a.legend(frameon=False, fontsize=8, loc="upper left")
    ax[0].text(28, 50, "QoS 1 ≥ 20%: sesiune\nblocată în brokerul amqtt\n(artefact, vezi raport)", fontsize=7.5, color=INK2, ha="center", va="center")
    save(fig, "exp1_qos_loss.png")


# ----------------------------------------------------------------------------------------------------------
# 2. Latență end-to-end
# ----------------------------------------------------------------------------------------------------------
def exp2(quick: bool) -> None:
    print("[2] Latență end-to-end (senzor→backend, comandă→ack)")
    n_status_rounds, n_cmds = (130, 1000) if not quick else (20, 100)
    with Procs(WORK / "exp2", BROKER) as P:
        P.start_broker(); P.start_backend(); P.start_gate("--delay", 0)
        api = Api(); api.user("own", "owner"); api.user("drv", "driver")
        rec = Recorder("A")
        sim = P.start_sim("sim_a", "--spots", 10, "--period", 0.1, "--count", n_status_rounds, "--qos", 1, "--prefix", "A")
        wait_proc(sim, 120); time.sleep(1.5)
        d = rec.snapshot(); rec.close()
        sensor_ms = [(rv - ts) * 1000 for _, _, ts, rv in d]
        # comenzi: un loc cu senzor online + rezervare activă; apeluri secvențiale prin API (cu JWT)
        P.start_sim("sim_b", "--spots", 1, "--period", 1, "--prefix", "A")
        time.sleep(3)
        rid = api.setup_reservation("A001")
        t0 = time.time()
        for _ in range(n_cmds):
            r = api.call("POST", f"/reservations/{rid}/open", "drv")
            assert r.status_code == 200, r.text
            time.sleep(0.03)
        time.sleep(3)
        db = sqlite3.connect(WORK / "exp2" / "backend.db")
        cmd_ms = [r[0] for r in db.execute("SELECT latency_ms FROM commands WHERE status='acked'")]
        failed = db.execute("SELECT COUNT(*) FROM commands WHERE status!='acked'").fetchone()[0]
    rows = []
    for name, vals in (("senzor→backend (status, QoS1)", sensor_ms), ("comandă→ack (open, QoS1)", cmd_ms)):
        s = lat_stats(vals); s["max"] = max(vals); rows.append({"metric": name, **s})
    pd.DataFrame(rows).to_csv(RESULTS / "exp2_latency_summary.csv", index=False)
    pd.DataFrame({"sensor_to_backend_ms": pd.Series(sensor_ms), "cmd_to_ack_ms": pd.Series(cmd_ms)}).to_csv(
        RESULTS / "exp2_latency_raw.csv", index=False)
    print(pd.DataFrame(rows).round(2).to_string(index=False), f"\n  comenzi neconfirmate: {failed}")
    fig, ax = figure(2, 5.2)
    for a, vals, color, title in ((ax[0], sensor_ms, C["blue"], "Senzor → backend (mesaj `status`)"),
                                  (ax[1], cmd_ms, C["orange"], "Comandă `open` → ack de la barieră")):
        v = np.sort(vals); a.plot(v, np.arange(1, len(v) + 1) / len(v) * 100, color=color, linewidth=1.8, label="ECDF")
        for q, ls in ((50, ":"), (95, "--"), (99, "-.")):
            x = np.percentile(vals, q); a.axvline(x, color=INK2, linestyle=ls, linewidth=1, label=f"p{q} = {x:.1f} ms")
        style(a, f"{title} (n={len(vals)})", "Latență (ms)", "Mesaje cu latență ≤ x (%)")
        a.legend(frameon=False, fontsize=8, loc="lower right")
    save(fig, "exp2_latency.png")


# ----------------------------------------------------------------------------------------------------------
# 3. Scalabilitate
# ----------------------------------------------------------------------------------------------------------
def exp3(quick: bool) -> None:
    print("[3] Scalabilitate: număr de locuri simulate")
    configs = [(10, 1.0), (100, 1.0), (500, 1.0), (1000, 1.0), (1000, 0.5), (1000, 0.25)]
    duration = 20 if not quick else 6
    if quick:
        configs = [(10, 1.0), (100, 1.0)]
    rows = []
    for n, period in configs:
        with Procs(WORK / "exp3", BROKER) as P:
            broker = P.start_broker(); backend = P.start_backend()
            rec = Recorder("S")
            sampler = Sampler({"broker": broker.pid, "backend": backend.pid}); sampler.start()
            rounds = max(2, int(duration / period))
            t0 = time.time()
            sim = P.start_sim("sim", "--spots", n, "--period", period, "--count", rounds, "--qos", 1,
                              "--max-inflight", 100, "--prefix", "S", "--drain-timeout", 30)
            wait_proc(sim, duration * 6 + 60); time.sleep(2)
            samples = sampler.stop(); d = rec.snapshot(); rec.close()
        first: dict[tuple, tuple] = {}
        for s, q, ts, rv in d:
            first.setdefault((s, q), (ts, rv))
        warm = t0 + 3
        lats = [(rv - ts) * 1000 for ts, rv in first.values() if rv > warm]
        sm = [x for x in samples if x["t"] > warm]
        lat = lat_stats(lats)
        row = dict(spots=n, period_s=period, offered_msg_s=n / period, sent=n * rounds, delivered=len(first),
                   delivery_rate=len(first) / (n * rounds), throughput_msg_s=len(first) / (rounds * period),
                   lat_p50_ms=lat["p50"], lat_p95_ms=lat["p95"], lat_p99_ms=lat["p99"],
                   broker_cpu_pct=st.mean(x["broker_cpu"] for x in sm) if sm else float("nan"),
                   backend_cpu_pct=st.mean(x["backend_cpu"] for x in sm) if sm else float("nan"),
                   broker_rss_mb=max(x["broker_rss_mb"] for x in sm) if sm else float("nan"),
                   backend_rss_mb=max(x["backend_rss_mb"] for x in sm) if sm else float("nan"),
                   p95_over_500ms=lat["p95"] > 500)
        rows.append(row)
        print(f"  {n} locuri @ {period}s: oferit {row['offered_msg_s']:.0f} msg/s, livrat {row['throughput_msg_s']:.0f} msg/s "
              f"({row['delivery_rate']:.1%}), p95={lat['p95']:.0f} ms, CPU broker {row['broker_cpu_pct']:.0f}% backend {row['backend_cpu_pct']:.0f}%")
    df = pd.DataFrame(rows); df.to_csv(RESULTS / "exp3_scalability.csv", index=False)
    x = df["offered_msg_s"]
    fig, ax = figure(3, 4.8)
    for col, label, color, mk in (("lat_p50_ms", "p50", C["aqua"], "^"), ("lat_p95_ms", "p95", C["blue"], "s"), ("lat_p99_ms", "p99", C["orange"], "o")):
        ax[0].plot(x, df[col], color=color, marker=mk, label=label, linewidth=1.6)
    ax[0].axhline(500, color=INK2, linestyle="--", linewidth=1, label="prag 500 ms"); ax[0].set_yscale("log"); ax[0].set_xscale("log")
    style(ax[0], "Latență senzor → abonat", "Încărcare oferită (mesaje/s, scară log)", "Latență (ms, scară log)")
    for col, label, color, mk in (("broker_cpu_pct", "broker (amqtt)", C["blue"], "s"), ("backend_cpu_pct", "backend", C["orange"], "o")):
        ax[1].plot(x, df[col], color=color, marker=mk, label=label, linewidth=1.6)
    ax[1].set_xscale("log"); style(ax[1], "CPU (un nucleu = 100%)", "Încărcare oferită (mesaje/s, scară log)", "CPU mediu (%)")
    for col, label, color, mk in (("broker_rss_mb", "broker (amqtt)", C["blue"], "s"), ("backend_rss_mb", "backend", C["orange"], "o")):
        ax[2].plot(x, df[col], color=color, marker=mk, label=label, linewidth=1.6)
    ax[2].set_xscale("log"); style(ax[2], "Memorie (RSS maxim)", "Încărcare oferită (mesaje/s, scară log)", "RSS (MB)")
    for a in ax:
        a.legend(frameon=False, fontsize=8)
    save(fig, "exp3_scalability.png")


# ----------------------------------------------------------------------------------------------------------
# 4. Robustețe: broker oprit, simulator oprit
# ----------------------------------------------------------------------------------------------------------
def poll_states(api: Api, stop_flag, out: list, interval: float = 0.25) -> None:
    while not stop_flag.is_set():
        t = time.time()
        try:
            spots = api.call("GET", "/spots", "own").json()
            c = {k: sum(1 for s in spots if s["state"] == k) for k in ("free", "occupied", "unknown")}
            out.append({"t": t, **c, "api_ok": 1})
        except Exception:
            out.append({"t": t, "free": 0, "occupied": 0, "unknown": 0, "api_ok": 0})
        stop_flag.wait(interval)


def run_4a_once(qos: int, rep: int) -> tuple[dict, list[dict]]:
    import threading
    with Procs(WORK / "exp4a", BROKER) as P:
        P.start_broker(); P.start_backend()
        api = Api(); api.user("own", "owner")
        n_spots = 5
        for i in range(1, n_spots + 1):
            api.call("POST", "/spots", "own", json={"id": f"A{i:03d}"})
        rec = Recorder("A")
        P.start_sim("sim", "--spots", n_spots, "--period", 0.5, "--qos", qos, "--prefix", "A")
        states: list[dict] = []; stop_flag = threading.Event()
        threading.Thread(target=poll_states, args=(api, stop_flag, states), daemon=True).start()
        time.sleep(8)
        t_down = time.time(); P.stop("broker", signal.SIGKILL)
        time.sleep(10)
        t_up = time.time(); P.start_broker()
        rec_back = None
        deadline = time.time() + 90
        while time.time() < deadline:      # recuperare: toate locurile cunoscute din nou (vizibil prin API)
            last = states[-1] if states else None
            if last and last["unknown"] == 0 and last["api_ok"] and time.time() > t_up + 0.5:
                rec_back = time.time() - t_up; break
            time.sleep(0.1)
        time.sleep(8)
        stop_flag.set()
        d = rec.snapshot(); rec.close()
    by_spot: dict[str, set] = {}
    for s_, q, _, _ in d:
        by_spot.setdefault(s_, set()).add(q)
    gaps = sum((max(v) - min(v) + 1) - len(v) for v in by_spot.values())    # goluri în `seq` (incl. cele din pană)
    sent_est = sum(max(v) for v in by_spot.values())
    unk = [x for x in states if x["unknown"] > 0 and t_down <= x["t"]]
    row = dict(qos=qos, repeat=rep, lost_messages=gaps, sent_est=sent_est, outage_s=t_up - t_down,
               first_unknown_after_s=(unk[0]["t"] - t_down) if unk else float("nan"),
               recovery_after_broker_up_s=rec_back if rec_back is not None else float("nan"))
    tl = [{"qos": qos, "repeat": rep, "t_rel": x["t"] - t_down, **{k: x[k] for k in ("free", "occupied", "unknown", "api_ok")}} for x in states]
    return row, tl


def exp4a(quick: bool) -> None:
    print("[4a] Broker oprit 10 s apoi repornit")
    reps = 3 if not quick else 1
    summary, timeline_all, discarded = [], [], 0
    for qos in (0, 1):
        for rep in range(reps):
            for attempt in range(3):
                row, tl = run_4a_once(qos, rep)
                if abs(row["outage_s"] - 10) <= 1.0:        # pana trebuie să dureze ~10 s; altfel harness-ul a fost blocat
                    break
                discarded += 1
                print(f"  (rulare invalidă: pana a durat {row['outage_s']:.1f}s în loc de 10s; repet)")
            summary.append(row); timeline_all += tl
            print(f"  QoS{qos} rep{rep}: pierdute {row['lost_messages']}/{row['sent_est']}, 'necunoscut' după {row['first_unknown_after_s']:.1f}s, "
                  f"recuperare {row['recovery_after_broker_up_s']:.1f}s după repornire")
    df = pd.DataFrame(summary); df.to_csv(RESULTS / "exp4a_broker_outage.csv", index=False)
    tl = pd.DataFrame(timeline_all); tl.to_csv(RESULTS / "exp4a_broker_outage_timeline.csv", index=False)
    if discarded:
        print(f"  rulări invalide aruncate și repetate: {discarded}")
    plot_exp4a(df, tl)


def plot_exp4a(df: pd.DataFrame, tl: pd.DataFrame) -> None:
    fig, ax = figure(2, 5.6)
    # curbele QoS 0 și QoS 1 sunt identice: QoS 0 gros dedesubt, QoS 1 punctat deasupra, ca să se vadă ambele
    for qos, color, lw, ls in ((0, C["orange"], 5.0, "-"), (1, C["blue"], 1.8, (0, (1.5, 1.5)))):
        g = tl[(tl.qos == qos) & (tl.repeat == 0)]
        ax[0].step(g["t_rel"], g["unknown"], where="post", color=color, label=f"QoS {qos}", linewidth=lw, linestyle=ls)
    ax[0].axvspan(0, 10, color=GRID, alpha=0.7, label="broker oprit")
    ax[0].set_xlim(-6, 30); style(ax[0], "Ce arată API-ul/dashboard-ul (repetarea 1; curbe identice)", "Timp față de oprirea brokerului (s)", "Locuri „necunoscute” (din 5)")
    ax[0].legend(frameon=False, fontsize=8)
    g = mean_std(df, ["qos"], "lost_messages")
    ax[1].bar([f"QoS {q}" for q in g["qos"]], g["mean"], yerr=g["std"], color=[C["orange"], C["blue"]], width=0.5, capsize=4)
    for i, v in enumerate(g["mean"]):
        ax[1].text(i, v + 3, f"{v:.0f}", ha="center", fontsize=9, color=INK)
    style(ax[1], "Mesaje pierdute în pana de 10 s (medie ± std, 3 repetări)", "", "Mesaje pierdute (goluri în `seq`)")
    save(fig, "exp4a_broker_outage.png")


def exp4b(quick: bool) -> None:
    print("[4b] Simulator oprit: după cât timp apar locurile ca offline")
    import threading
    reps = 3 if not quick else 1
    rows = []
    modes = {"kill -9 (last will)": signal.SIGKILL, "SIGSTOP (tăcere, fără last will)": signal.SIGSTOP,
             "SIGTERM (oprire curată)": signal.SIGTERM}
    for mode, sig in modes.items():
        for rep in range(reps):
            with Procs(WORK / "exp4b", BROKER) as P:
                P.start_broker(); P.start_backend()
                api = Api(); api.user("own", "owner")
                for i in range(1, 6):
                    api.call("POST", "/spots", "own", json={"id": f"A{i:03d}"})
                sim = P.start_sim("sim", "--spots", 5, "--period", 2, "--prefix", "A")
                states: list[dict] = []; stop_flag = threading.Event()
                threading.Thread(target=poll_states, args=(api, stop_flag, states, 0.1), daemon=True).start()
                time.sleep(7)
                assert states[-1]["unknown"] == 0, states[-1]
                t0 = time.time()
                sim.send_signal(sig)
                detected = None
                while time.time() < t0 + 40:
                    if states and states[-1]["unknown"] == 5 and states[-1]["t"] > t0:
                        detected = states[-1]["t"] - t0; break
                    time.sleep(0.05)
                stop_flag.set()
                if mode.startswith("SIGSTOP"):
                    sim.send_signal(signal.SIGCONT)
            rows.append(dict(mode=mode, repeat=rep, detect_s=detected if detected is not None else float("nan")))
            print(f"  {mode} rep{rep}: offline după {detected if detected is None else round(detected, 2)} s")
    df = pd.DataFrame(rows); df.to_csv(RESULTS / "exp4b_simulator_stop.csv", index=False)
    g = mean_std(df, ["mode"], "detect_s")
    fig, ax = figure(1, 6.4)
    colors = [C["orange"], C["aqua"], C["blue"]]
    ax[0].bar(range(len(g)), g["mean"], yerr=g["std"], color=colors, width=0.55, capsize=4)
    ax[0].set_xticks(range(len(g))); ax[0].set_xticklabels([m.replace(" (", "\n(") for m in g["mode"]], fontsize=8)
    ax[0].axhline(6, color=INK2, linestyle="--", linewidth=1); ax[0].text(2.45, 6.15, "STALE_AFTER_S = 6 s", fontsize=8, color=INK2, ha="right")
    style(ax[0], "Timp până toate locurile devin „necunoscute” (medie ± std, 3 repetări)", "", "Timp de detecție (s)")
    save(fig, "exp4b_simulator_stop.png")


# ----------------------------------------------------------------------------------------------------------
# 5. Actuator defect
# ----------------------------------------------------------------------------------------------------------
def exp5(quick: bool) -> None:
    print("[5] Actuator defect: gate --fail 0.3")
    reps, n_cmds = (3, 100) if not quick else (1, 30)
    rows = []
    for rep in range(reps):
        with Procs(WORK / "exp5", BROKER) as P:
            P.start_broker(); P.start_backend(ACK_TIMEOUT_S=1.0, MAX_ATTEMPTS=2)
            P.start_gate("--fail", 0.3, "--delay", 0, "--seed", rep)
            api = Api(); api.user("own", "owner"); api.user("drv", "driver")
            P.start_sim("sim", "--spots", 1, "--period", 1, "--prefix", "A"); time.sleep(3)
            rid = api.setup_reservation("A001")
            for _ in range(n_cmds):
                assert api.call("POST", f"/reservations/{rid}/open", "drv").status_code == 200
                time.sleep(0.05)
            time.sleep(4)
            db = sqlite3.connect(WORK / "exp5" / "backend.db")
            res = db.execute("SELECT status, attempts, COUNT(*) FROM commands GROUP BY status, attempts").fetchall()
            api_stats = api.call("GET", "/stats", "drv").json()["commands"]
        cnt = {(s, a): n for s, a, n in res}
        first, retry, failed = cnt.get(("acked", 1), 0), cnt.get(("acked", 2), 0), cnt.get(("failed", 2), 0)
        pending = n_cmds - first - retry - failed
        rows.append(dict(repeat=rep, commands=n_cmds, acked_first_try=first, acked_after_retry=retry, failed=failed, pending=pending,
                         failed_pct=100 * failed / n_cmds, api_stats=json.dumps(api_stats)))
        print(f"  rep{rep}: {first} la prima încercare, {retry} după retry, {failed} failed (pending {pending})")
    df = pd.DataFrame(rows); df.to_csv(RESULTS / "exp5_actuator_fail.csv", index=False)
    fig, ax = figure(1, 6.0)
    exp = {"acked_first_try": 70, "acked_after_retry": 21, "failed": 9}
    labels = ["confirmate la\nprima încercare", "confirmate după\nretry", "failed\n(după retry)"]
    obs = [df[c].sum() / df["commands"].sum() * 100 for c in exp]
    xs = np.arange(3)
    ax[0].bar(xs - 0.2, obs, 0.38, color=C["blue"], label="măsurat (3 × 100 comenzi)")
    ax[0].bar(xs + 0.2, list(exp.values()), 0.38, color=INK2, alpha=0.55, label="teoretic: 70 / 21 / 9 (p=0,3; 2 încercări)")
    for x, v in zip(xs - 0.2, obs):
        ax[0].text(x, v + 1, f"{v:.0f}%", ha="center", fontsize=8, color=INK)
    ax[0].set_xticks(xs); ax[0].set_xticklabels(labels, fontsize=8)
    style(ax[0], "Soarta comenzilor cu actuator defect (--fail 0.3)", "", "Comenzi (%)")
    ax[0].legend(frameon=False, fontsize=8)
    save(fig, "exp5_actuator_fail.png")


EXPS = {"1": exp1, "2": exp2, "3": exp3, "4": lambda q: (exp4a(q), exp4b(q)), "4a": exp4a, "4b": exp4b, "5": exp5}


def main() -> None:
    global BROKER
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="1,2,3,4,5")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--replot", action="store_true", help="redesenează graficele din CSV-urile existente (fără rerulare)")
    ap.add_argument("--broker", default="amqtt", choices=["amqtt", "mosquitto"])
    a = ap.parse_args()
    BROKER = a.broker
    if a.replot:
        plot_exp1(pd.read_csv(RESULTS / "exp1_qos_loss.csv"))
        plot_exp4a(pd.read_csv(RESULTS / "exp4a_broker_outage.csv"), pd.read_csv(RESULTS / "exp4a_broker_outage_timeline.csv")); return
    RESULTS.mkdir(parents=True, exist_ok=True); WORK.mkdir(parents=True, exist_ok=True)
    meta = {"broker": BROKER, "quick": a.quick, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    for k in a.only.split(","):
        t0 = time.time(); EXPS[k.strip()](a.quick); print(f"  (durată {time.time() - t0:.0f}s)")
    (RESULTS / "run_meta.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
