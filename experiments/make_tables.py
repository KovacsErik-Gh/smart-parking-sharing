"""Generează tabelele Markdown din CSV-urile din experiments/results/ (nicio valoare scrisă de mână).

    python -m experiments.make_tables  > experiments/results/tables.md
"""
from pathlib import Path

import pandas as pd

R = Path(__file__).parent / "results"


def md(df: pd.DataFrame, floatfmt: str = "{:.1f}") -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(floatfmt.format(v) if isinstance(v, float) else str(v) for v in r) + " |")
    return "\n".join(out)


def ms(g, col):
    return g[col].agg(["mean", "std"]).fillna(0)


def main() -> None:
    print("## ML (split temporal, 3 repetări)\n")
    m = pd.read_csv(R / "ml_metrics_summary.csv")
    m = m[m.horizon.isin(["all", "h1-3", "h4-12", "h13-24"])]
    t = m.assign(MAE=m.mae_mean.map("{:.3f}".format) + " ± " + m.mae_std.map("{:.3f}".format),
                 Brier=m.brier_mean.map("{:.3f}".format), Acuratete=(m.accuracy_mean * 100).map("{:.1f}%".format),
                 LogLoss=m.logloss_mean.map("{:.2f}".format))[["model", "horizon", "MAE", "Brier", "Acuratete", "LogLoss"]]
    print(md(t))

    print("\n## Exp. 1: QoS 0 vs QoS 1 (medie pe 3 repetări; 150 mesaje/rulare)\n")
    d = pd.read_csv(R / "exp1_qos_loss.csv")
    g = d.groupby(["loss_pct", "qos"]).agg(livrate_pct=("delivered_unique", lambda x: 100 * x.mean() / 150),
                                           duplicate=("duplicates", "mean"), p50_ms=("lat_p50_ms", "mean"),
                                           p95_ms=("lat_p95_ms", "mean"), backend_lost=("backend_lost_detected", "mean"),
                                           proxy_dropped=("proxy_dropped", "mean")).reset_index()
    print(md(g))

    print("\n## Exp. 2: latență\n")
    print(md(pd.read_csv(R / "exp2_latency_summary.csv"), "{:.2f}"))

    print("\n## Exp. 3: scalabilitate\n")
    s = pd.read_csv(R / "exp3_scalability.csv")
    print(md(s[["spots", "period_s", "offered_msg_s", "throughput_msg_s", "delivery_rate", "lat_p50_ms", "lat_p95_ms", "lat_p99_ms",
                "broker_cpu_pct", "backend_cpu_pct", "broker_rss_mb", "backend_rss_mb", "p95_over_500ms"]], "{:.2f}"))

    print("\n## Exp. 4a: broker oprit 10 s\n")
    a = pd.read_csv(R / "exp4a_broker_outage.csv")
    print(md(a.groupby("qos").agg(pierdute=("lost_messages", "mean"), trimise_est=("sent_est", "mean"), pana_s=("outage_s", "mean"),
                                  necunoscut_dupa_s=("first_unknown_after_s", "mean"),
                                  recuperare_dupa_repornire_s=("recovery_after_broker_up_s", "mean")).reset_index(), "{:.1f}"))

    print("\n## Exp. 4b: simulator oprit\n")
    b = pd.read_csv(R / "exp4b_simulator_stop.csv")
    print(md(b.groupby("mode").detect_s.agg(["mean", "std", "min", "max"]).reset_index(), "{:.2f}"))

    print("\n## Exp. 5: actuator defect (--fail 0.3)\n")
    f = pd.read_csv(R / "exp5_actuator_fail.csv")
    print(md(f[["repeat", "commands", "acked_first_try", "acked_after_retry", "failed", "pending"]]))
    tot = f.commands.sum()
    print(f"\nTotal {tot} comenzi: {100 * f.acked_first_try.sum() / tot:.1f}% la prima încercare, "
          f"{100 * f.acked_after_retry.sum() / tot:.1f}% după retry, {100 * f.failed.sum() / tot:.1f}% failed.")


if __name__ == "__main__":
    main()
