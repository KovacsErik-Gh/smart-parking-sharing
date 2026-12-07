"""Antrenare + evaluare (script separat de serviciile live). Salvează modelul pe disc.

    python -m ml.train                       # date sintetice, 3 repetări cu seed-uri diferite
    python -m ml.train --csv data/real.csv   # istoric real (ts,spot_id,occupied)
    python -m ml.train --model-only          # doar modelul, fără să rescrie experiments/results/

Evaluare cu SPLIT TEMPORAL: primele 80% din timp pentru antrenare, ultimele 20% pentru test. Țintele din
test sunt toate ulterioare oricărei ținte din antrenare. Se compară cu două baseline-uri:
media pe (loc, zi a săptămânii, oră) calculată doar pe antrenare, și persistența (starea curentă).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

from ml import data as mldata
from ml.features import FEATURES, build_dataset

MODEL_PATH = Path("models/occupancy.joblib")
RESULTS = Path("experiments/results")
BUCKETS = {"h1-3": (1, 3), "h4-12": (4, 12), "h13-24": (13, 24)}


def temporal_split(hist: pd.DataFrame, frac: float = 0.8) -> int:
    """Poziția (index orar) de la care începe testul."""
    return int(hist.groupby("spot_id").size().min() * frac)


def fit(hist: pd.DataFrame, split: int, seed: int = 0):
    codes = {s: i for i, s in enumerate(sorted(hist["spot_id"].unique()))}
    ds = build_dataset(hist, codes)
    train, test = ds[ds["target_pos"] < split], ds[ds["origin"] >= split]
    assert train["target_pos"].max() < test["target_pos"].min(), "scurgere temporală"
    # baseline: media pe (loc, dow, oră) doar din seria de antrenare
    hh = hist.copy()
    hh["pos"] = hh.groupby("spot_id").cumcount()
    hh = hh[hh["pos"] < split]
    hh["dow"], hh["hour"] = hh["ts"].dt.day_of_week, hh["ts"].dt.hour
    table = hh.groupby(["spot_id", "dow", "hour"])["occupied"].mean()
    model = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.1, max_leaf_nodes=31,
                                           categorical_features=["spot_code"], random_state=seed)
    model.fit(train[FEATURES], train["y"])
    return model, codes, table, train, test


def predict_baseline(table: pd.Series, test: pd.DataFrame) -> np.ndarray:
    keys = pd.MultiIndex.from_arrays([test["spot_id"], test["dow"], test["hour"]])
    return table.reindex(keys).fillna(table.mean()).to_numpy()


def metrics(y: np.ndarray, p: np.ndarray) -> dict:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return {"mae": float(np.mean(np.abs(y - p))), "brier": float(np.mean((y - p) ** 2)),
            "accuracy": float(np.mean((p >= 0.5) == y)),
            "logloss": float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))}


def evaluate(hist: pd.DataFrame, seed: int = 0) -> tuple[list[dict], tuple]:
    split = temporal_split(hist)
    model, codes, table, train, test = fit(hist, split, seed)
    preds = {"baseline_mean_dow_hour": predict_baseline(table, test),
             "persistence": test["occ_now"].fillna(0.5).to_numpy(),
             "hist_gradient_boosting": model.predict_proba(test[FEATURES])[:, 1]}
    y = test["y"].to_numpy()
    rows = []
    for name, p in preds.items():
        rows.append({"model": name, "horizon": "all", **metrics(y, p)})
        for b, (lo, hi) in BUCKETS.items():
            m = ((test["h"] >= lo) & (test["h"] <= hi)).to_numpy()
            rows.append({"model": name, "horizon": b, **metrics(y[m], p[m])})
    info = {"train_rows": len(train), "test_rows": len(test), "split_pos": split}
    return rows, (model, codes, table, info)


def plot(summary: pd.DataFrame, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    horizons = ["h1-3", "h4-12", "h13-24", "all"]
    models = list(summary["model"].unique())
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for ax, metric, label in zip(axes, ["mae", "accuracy"], ["MAE (probabilitate vs. real)", "Acuratețe (prag 0.5)"]):
        w = 0.8 / len(models)
        for i, m in enumerate(models):
            s = summary[summary["model"] == m].set_index("horizon").loc[horizons]
            ax.bar(np.arange(len(horizons)) + i * w, s[f"{metric}_mean"], w, yerr=s[f"{metric}_std"], label=m, capsize=3)
        ax.set_xticks(np.arange(len(horizons)) + w); ax.set_xticklabels(horizons)
        ax.set_xlabel("Orizont de predicție (ore)"); ax.set_ylabel(label); ax.set_title(label + " pe setul de test temporal")
        ax.grid(axis="y", alpha=.3)
    axes[0].legend(fontsize=8)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", help="istoric real (ts,spot_id,occupied)")
    ap.add_argument("--spots", type=int, default=20)
    ap.add_argument("--days", type=int, default=56)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--out", default=str(MODEL_PATH))
    ap.add_argument("--model-only", action="store_true", help="o singură repetare, doar modelul (fără rezultate)")
    a = ap.parse_args()
    if a.model_only:
        a.repeats = 1

    all_rows = []
    for r in range(a.repeats if not a.csv else 1):
        hist = mldata.load_csv(a.csv) if a.csv else mldata.generate_history(a.spots, a.days, seed=r)
        rows, artifacts = evaluate(hist, seed=r)
        all_rows += [{**x, "repeat": r} for x in rows]
        if r == 0:
            first = artifacts
        print(f"repetarea {r}: " + ", ".join(f"{x['model']}={x['mae']:.3f}" for x in rows if x["horizon"] == "all"))
    model, codes, table, info = first
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "spot_codes": codes, "features": FEATURES, "info": info,
                 "data": a.csv or f"synthetic(spots={a.spots},days={a.days},seed=0)"}, a.out)
    print(f"model salvat: {a.out}")
    if a.model_only:
        return

    RESULTS.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(all_rows)
    df.to_csv(RESULTS / "ml_metrics_runs.csv", index=False)
    summary = df.groupby(["model", "horizon"])[["mae", "brier", "accuracy", "logloss"]].agg(["mean", "std"])
    summary.columns = [f"{m}_{s}" for m, s in summary.columns]
    summary = summary.reset_index()
    summary.to_csv(RESULTS / "ml_metrics_summary.csv", index=False)
    plot(summary, RESULTS / "ml_occupancy_comparison.png")

    (RESULTS / "ml_metrics.json").write_text(json.dumps(
        {"data": a.csv or "synthetic", "repeats": int(df["repeat"].nunique()), **info}, indent=1))
    print(summary[summary["horizon"] == "all"].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
