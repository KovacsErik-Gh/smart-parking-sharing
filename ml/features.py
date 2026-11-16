"""Features pentru predicția ocupării. Origine t (momentul prognozei), orizont h (1..24 ore) => țintă la t+h.

NU se folosesc date din viitor: toate features-urile derivă din valori observate la momentul <= t
(ocuparea curentă, media ultimelor 6 ore, aceeași oră cu 24h/168h în urmă relativ la ținta t+h) și din
calendarul țintei (ora, ziua săptămânii), care e cunoscut în avans.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

MAX_H = 24
LAG_DAY, LAG_WEEK = 24, 168
FEATURES = ["spot_code", "h", "dow", "hour", "occ_now", "mean6", "lag24", "lag168"]


def _at(occ: np.ndarray, pos: np.ndarray, limit: np.ndarray) -> np.ndarray:
    """occ[pos] cu NaN pentru pozițiile din afara istoricului sau mai noi decât momentul t (`limit`)."""
    ok = (pos >= 0) & (pos <= limit) & (pos < len(occ))
    return np.where(ok, occ[np.clip(pos, 0, len(occ) - 1)], np.nan)


def build_features(occ: np.ndarray, times: pd.DatetimeIndex, spot_code: float,
                   origins: np.ndarray, horizons: np.ndarray) -> pd.DataFrame:
    """Rânduri (origin, h) pentru o singură serie orară `occ` (poate conține NaN).

    `times` e indexul orar al lui `occ`; poate fi extins în viitor pentru calendar (len(times) >= len(occ))."""
    o = np.repeat(origins, len(horizons))
    h = np.tile(horizons, len(origins))
    target = o + h
    tt = times[0] + pd.to_timedelta(target, unit="h")
    last6 = np.stack([_at(occ, o - k, o) for k in range(6)])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mean6 = np.nanmean(last6, axis=0)
    return pd.DataFrame({
        "spot_code": spot_code, "h": h, "dow": tt.day_of_week.to_numpy(), "hour": tt.hour.to_numpy(),
        "occ_now": _at(occ, o, o), "mean6": mean6,
        "lag24": _at(occ, target - LAG_DAY, o), "lag168": _at(occ, target - LAG_WEEK, o),
    })


def build_dataset(hist: pd.DataFrame, spot_codes: dict[str, int], t_min: int = LAG_WEEK) -> pd.DataFrame:
    """Dataset complet cu etichetă `y` (ocupat la t+h) și `target_pos` (poziția țintei, pentru split temporal)."""
    parts = []
    for spot, g in hist.groupby("spot_id"):
        g = g.sort_values("ts")
        occ = g["occupied"].to_numpy(dtype=float)
        times = pd.DatetimeIndex(g["ts"])
        n = len(occ)
        origins = np.arange(t_min, n - 1)
        hs = np.arange(1, MAX_H + 1)
        df = build_features(occ, times, spot_codes.get(spot, np.nan), origins, hs)
        df["origin"] = np.repeat(origins, len(hs)); df["target_pos"] = df["origin"] + df["h"]
        df = df[df["target_pos"] < n].copy()
        df["y"] = occ[df["target_pos"].to_numpy()].astype(int)
        df["spot_id"] = spot
        parts.append(df)
    return pd.concat(parts, ignore_index=True)
