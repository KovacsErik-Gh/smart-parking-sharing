"""Predictor live: încarcă modelul de pe disc la pornire și prezice ocuparea pentru următoarele ore."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ml.features import FEATURES, LAG_WEEK, build_features

log = logging.getLogger("predictor")
HOUR = 3600


def hourly_series(events: list[tuple[float, int]], now_ts: float, n: int = LAG_WEEK + 1) -> tuple[np.ndarray, pd.DatetimeIndex]:
    """Serie orară din evenimente (ts, occupied) la schimbare. Valoarea orei = starea la începutul ei
    (ultima oră = starea curentă). Orele dinaintea primului eveniment sunt NaN (istoric insuficient)."""
    origin = int(now_ts // HOUR) * HOUR
    starts = [origin - (n - 1 - i) * HOUR for i in range(n)]
    ev_ts = np.array([e[0] for e in events]) if events else np.array([])
    ev_val = np.array([e[1] for e in events], dtype=float) if events else np.array([])
    occ = np.full(n, np.nan)
    for i, start in enumerate(starts):
        cutoff = now_ts if i == n - 1 else start
        j = np.searchsorted(ev_ts, cutoff, side="right") - 1
        if j >= 0:
            occ[i] = ev_val[j]
    times = pd.DatetimeIndex([datetime.fromtimestamp(s, timezone.utc) for s in starts])
    return occ, times


def suggest_windows(times: list[datetime], probs: list[float], threshold: float = 0.3, min_len: int = 2) -> list[dict]:
    """Intervale contigue (>= min_len ore) în care probabilitatea de ocupare e sub prag: bune de listat."""
    out, start = [], None
    for i, p in enumerate(list(probs) + [1.0]):          # santinelă ca să închidem ultimul interval
        if p < threshold and start is None:
            start = i
        elif p >= threshold and start is not None:
            if i - start >= min_len:
                out.append({"start": times[start].isoformat(), "end": (times[i - 1] + pd.Timedelta(hours=1)).isoformat(),
                            "hours": i - start, "mean_p_occupied": float(np.mean(probs[start:i]))})
            start = None
    return out


class OccupancyPredictor:
    def __init__(self, bundle: dict):
        self.model, self.codes = bundle["model"], bundle["spot_codes"]
        self.features, self.info, self.data = bundle["features"], bundle["info"], bundle["data"]
        assert self.features == FEATURES, "modelul a fost antrenat cu alte features"

    @classmethod
    def load(cls, path: str | Path) -> "OccupancyPredictor | None":
        try:
            return cls(joblib.load(path))
        except FileNotFoundError:
            log.warning("model lipsă la %s: rulează `python -m ml.train`", path)
            return None

    def forecast(self, spot_id: str, events: list[tuple[float, int]], now_ts: float, hours: int = 24) -> dict:
        occ, times = hourly_series(events, now_ts)
        origin = len(occ) - 1
        hs = np.arange(1, min(hours, 24) + 1)
        X = build_features(occ, times, self.codes.get(spot_id, np.nan), np.array([origin]), hs)
        probs = self.model.predict_proba(X[self.features])[:, 1]
        target_times = [times[origin].to_pydatetime() + pd.Timedelta(hours=int(h)) for h in hs]
        return {"spot_id": spot_id, "history_hours": int(np.sum(~np.isnan(occ))), "model_data": self.data,
                "forecast": [{"ts": t.isoformat(), "p_occupied": float(p)} for t, p in zip(target_times, probs)],
                "_times": target_times, "_probs": probs.tolist()}
