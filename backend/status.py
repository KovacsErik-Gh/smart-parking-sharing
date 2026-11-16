"""Starea live a senzorilor (în memorie, reconstruită din mesajele retained) + detecție pierderi din seq."""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

import common


@dataclass
class SpotLive:
    occupied: bool = False
    last_ts: float = 0.0       # ts-ul senzorului (UTC)
    last_seq: int = 0
    received: int = 0
    lost: int = 0
    duplicates: int = 0


def classify_seq(last_seq: int, seq: int) -> tuple[int, int, bool]:
    """Returnează (pierdute, duplicate, resetare). seq < last => senzorul a repornit."""
    if last_seq == 0:
        return 0, 0, False
    if seq == last_seq:
        return 0, 1, False
    if seq < last_seq:
        return 0, 0, True
    return seq - last_seq - 1, 0, False


class StatusTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.spots: dict[str, SpotLive] = {}
        self.latencies_ms: deque[float] = deque(maxlen=50000)
        self.simulator_online: bool | None = None

    def update(self, spot_id: str, seq: int, ts: float, occupied: bool, recv_ts: float,
               retained: bool = False) -> bool:
        """Actualizează starea; întoarce True dacă ocuparea s-a schimbat (pentru log)."""
        with self._lock:
            s = self.spots.setdefault(spot_id, SpotLive())
            lost, dup, reset = classify_seq(s.last_seq, seq)
            changed = s.received == 0 or s.occupied != occupied
            s.lost += lost; s.duplicates += dup
            if not dup:
                s.last_seq = seq
            if not retained:           # mesajele retained vechi nu au latență reală
                self.latencies_ms.append((recv_ts - ts) * 1000)
            s.received += 1
            s.occupied, s.last_ts = occupied, max(s.last_ts, ts)
            return changed

    def state_of(self, spot_id: str, at: float | None = None) -> str:
        """free | occupied | unknown (necunoscut dacă senzorul tace sau simulatorul e offline)."""
        at = at or common.now()
        with self._lock:
            s = self.spots.get(spot_id)
            if s is None or at - s.last_ts > common.STALE_AFTER_S or self.simulator_online is False:
                return "unknown"
            return "occupied" if s.occupied else "free"

    def snapshot(self, spot_id: str) -> dict:
        with self._lock:
            s = self.spots.get(spot_id) or SpotLive()
            return {"last_seen": s.last_ts or None, "received": s.received, "lost": s.lost,
                    "duplicates": s.duplicates}

    def loss_totals(self) -> dict:
        with self._lock:
            rec = sum(s.received for s in self.spots.values())
            lost = sum(s.lost for s in self.spots.values())
            dup = sum(s.duplicates for s in self.spots.values())
        return {"received": rec, "lost": lost, "duplicates": dup,
                "loss_rate": lost / (rec + lost) if rec + lost else 0.0}

    def latency_values(self) -> list[float]:
        with self._lock:
            return list(self.latencies_ms)


def percentiles(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    def p(q: float) -> float:
        return v[min(len(v) - 1, int(q * len(v)))]
    return {"n": len(v), "mean": sum(v) / len(v), "p50": p(.5), "p95": p(.95), "p99": p(.99), "max": v[-1]}
