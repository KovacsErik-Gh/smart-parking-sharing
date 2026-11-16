"""Istoric de ocupare: generator sintetic (implicit) sau încărcare din CSV (ts,spot_id,occupied).

Format CSV (compatibil cu `spot_simulator --csv`): ts = epoch UTC, spot_id, occupied = 0/1.
Datele reale (PKLot, Melbourne On-street Parking) se convertesc în acest format și se pasează cu --csv.
Seria e rezamplată la 1 oră: valoarea = ocuparea dominantă (media > 0.5) în ora respectivă.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

PROFILES = ("office", "residential", "mixed")


def _base_prob(profile: str, hour: np.ndarray, weekday: np.ndarray) -> np.ndarray:
    work = (weekday < 5) & (hour >= 8) & (hour < 18)
    night = (hour >= 19) | (hour < 7)
    if profile == "office":                       # ocupat în timpul zilei de lucru
        return np.where(work, 0.85, 0.08)
    if profile == "residential":                  # ocupat noaptea și în weekend
        return np.where(night | (weekday >= 5), 0.85, 0.2)
    return np.where(work, 0.55, np.where(night, 0.45, 0.3))


def generate_history(n_spots: int = 20, days: int = 56, seed: int = 0,
                     start: str = "2026-01-05") -> pd.DataFrame:
    """Ocupare orară cu tipar zilnic/săptămânal per profil, persistență și zile atipice (sărbători)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * 24, freq="h", tz="UTC")
    hour, weekday = idx.hour.to_numpy(), idx.day_of_week.to_numpy()
    holiday = rng.random(days) < 0.06                     # ~6% zile atipice: tiparul de lucru dispare
    rows = []
    for i in range(n_spots):
        profile = PROFILES[i % 3]
        p = _base_prob(profile, hour, weekday).copy()
        h_mask = np.repeat(holiday, 24)
        p[h_mask] = 0.5 * p[h_mask] + 0.1
        p = np.clip(p + rng.normal(0, 0.05, len(p)), 0.02, 0.98)
        occ = np.zeros(len(p), dtype=int)
        for t in range(len(p)):
            stay = t > 0 and rng.random() < 0.4           # inerție: starea precedentă persistă
            occ[t] = occ[t - 1] if stay else int(rng.random() < p[t])
        rows.append(pd.DataFrame({"ts": idx, "spot_id": f"A{i + 1:03d}", "occupied": occ}))
    return pd.concat(rows, ignore_index=True)


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["ts"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df["occupied"] = df["occupied"].astype(float)
    out = (df.set_index("ts").groupby("spot_id")["occupied"].resample("1h").mean().reset_index())
    out = out.dropna()
    out["occupied"] = (out["occupied"] > 0.5).astype(int)
    return out


def to_csv(df: pd.DataFrame, path: str) -> None:
    out = df.copy()
    out["ts"] = (out["ts"] - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(seconds=1)
    out.to_csv(path, index=False)


def main() -> None:
    ap = argparse.ArgumentParser(description="Generează istoric sintetic de ocupare (CSV)")
    ap.add_argument("--spots", type=int, default=20)
    ap.add_argument("--days", type=int, default=56)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="data/synthetic_history.csv")
    a = ap.parse_args()
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    df = generate_history(a.spots, a.days, a.seed)
    to_csv(df, a.out)
    print(f"{len(df)} rânduri ({a.spots} locuri x {a.days} zile) -> {a.out}; ocupare medie {df['occupied'].mean():.2f}")


if __name__ == "__main__":
    main()
