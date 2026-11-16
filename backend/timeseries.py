"""Serie de timp în InfluxDB 2.x (opțional, activat de INFLUX_URL). SQLite rămâne pentru date relaționale.

Scrie prin HTTP (line protocol) în batch-uri, pe un thread separat: dacă Influx e căzut,
mesajele se aruncă (coadă limitată) și backend-ul nu se blochează.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time

import requests

log = logging.getLogger("timeseries")


def esc_tag(v: str) -> str:
    """Escapare tag în line protocol (virgulă, spațiu, '='); newline-urile sunt respinse."""
    if "\n" in v or "\r" in v:
        raise ValueError("newline în tag")
    return v.replace("\\", "\\\\").replace(",", "\\,").replace(" ", "\\ ").replace("=", "\\=")


class TimeseriesSink:
    def __init__(self) -> None:
        self.url = os.getenv("INFLUX_URL")
        self.org = os.getenv("INFLUX_ORG", "parking")
        self.bucket = os.getenv("INFLUX_BUCKET", "parking")
        self.token = os.getenv("INFLUX_TOKEN", "")
        if self.url and not self.token:
            log.warning("INFLUX_URL setat dar INFLUX_TOKEN lipsește: serie de timp dezactivată")
            self.url = None
        self.q: queue.Queue[str] = queue.Queue(maxsize=50000)
        self.dropped = 0
        if self.url:
            threading.Thread(target=self._flush_loop, daemon=True).start()

    def _put(self, line: str) -> None:
        if not self.url:
            return
        try:
            self.q.put_nowait(line)
        except queue.Full:
            self.dropped += 1

    def status(self, spot_id: str, seq: int, ts: float, occupied: bool, recv: float, retained: bool, tracker) -> None:
        snap = tracker.snapshot(spot_id)
        fields = f"occupied={int(occupied)}i,seq={seq}i,lost={snap['lost']}i"
        if not retained:
            fields += f",latency_ms={(recv - ts) * 1000:.3f}"
        self._put(f"spot_status,spot={esc_tag(spot_id)} {fields} {int(recv * 1e9)}")

    def reservation(self, spot_id: str, price: float, ts: float) -> None:
        self._put(f"reservation,spot={esc_tag(spot_id)} price={price} {int(ts * 1e9)}")

    def command(self, spot_id: str, latency_ms: float, ts: float) -> None:
        self._put(f"command,spot={esc_tag(spot_id)} latency_ms={latency_ms:.3f} {int(ts * 1e9)}")

    def _flush_loop(self) -> None:
        endpoint = f"{self.url}/api/v2/write?org={self.org}&bucket={self.bucket}&precision=ns"
        headers = {"Authorization": f"Token {self.token}"}
        while True:
            time.sleep(1)
            lines = []
            while len(lines) < 5000:
                try:
                    lines.append(self.q.get_nowait())
                except queue.Empty:
                    break
            if not lines:
                continue
            try:
                r = requests.post(endpoint, data="\n".join(lines), headers=headers, timeout=5)
                if r.status_code >= 300:
                    log.warning("influx a răspuns %s: %s", r.status_code, r.text[:100])
            except requests.RequestException as exc:
                log.warning("influx indisponibil (%s); %d puncte aruncate", exc, len(lines))
