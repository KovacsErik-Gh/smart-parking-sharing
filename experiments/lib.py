"""Utilitare pentru experimente: pornirea nodurilor ca procese reale, client API, înregistrare mesaje, eșantionare CPU/RAM."""
from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import psutil
import requests

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
BROKER_PORT, PROXY_PORT, API_PORT = 18830, 18831, 18000
API = f"http://127.0.0.1:{API_PORT}"
PROV_KEY, JWT_SECRET, PASSWORD = "exp-provisioning-key", "exp-jwt-secret-exp-jwt-secret-exp-jwt-secret", "parola-experiment-1"


def wait_port(port: int, timeout: float = 15) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close(); return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"portul {port} nu răspunde")


def pct(values, q: float) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float("nan")


def lat_stats(values_ms: list[float]) -> dict:
    if not values_ms:
        return {"n": 0, "mean": float("nan"), "p50": float("nan"), "p95": float("nan"), "p99": float("nan")}
    return {"n": len(values_ms), "mean": sum(values_ms) / len(values_ms), "p50": pct(values_ms, .5),
            "p95": pct(values_ms, .95), "p99": pct(values_ms, .99)}


class Procs:
    """Gestionează procesele pornite; le oprește la ieșire."""
    def __init__(self, workdir: Path, broker_cmd: str = "amqtt"):
        self.workdir, self.procs, self.broker_cmd = workdir, {}, broker_cmd
        self.workdir.mkdir(parents=True, exist_ok=True)

    def env(self, **extra) -> dict:
        base = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT), "LOG_LEVEL": "WARNING",
                "MQTT_HOST": "127.0.0.1", "MQTT_PORT": str(BROKER_PORT)}
        return {**base, **{k: str(v) for k, v in extra.items()}}

    def start(self, name: str, args: list[str], env: dict | None = None) -> subprocess.Popen:
        log = open(self.workdir / f"{name}.log", "w")
        p = subprocess.Popen(args, cwd=ROOT, env=env or self.env(), stdout=log, stderr=subprocess.STDOUT)
        self.procs[name] = p
        return p

    def start_broker(self) -> subprocess.Popen:
        if self.broker_cmd == "mosquitto":      # NETESTAT: necesită `mosquitto` instalat în PATH
            conf = self.workdir / "mosquitto.conf"
            conf.write_text(f"listener {BROKER_PORT} 127.0.0.1\nallow_anonymous true\nmax_queued_messages 0\n")
            p = self.start("broker", ["mosquitto", "-c", str(conf)])
        else:
            p = self.start("broker", [PY, "tools/dev_broker.py"], self.env())
        wait_port(BROKER_PORT)
        return p

    def stop(self, name: str, sig=signal.SIGTERM, wait: bool = True) -> None:
        p = self.procs.pop(name, None)
        if p and p.poll() is None:
            p.send_signal(sig)
            if wait:
                try:
                    p.wait(8)
                except subprocess.TimeoutExpired:
                    p.kill(); p.wait(3)

    def start_backend(self, **env) -> subprocess.Popen:
        db = self.workdir / "backend.db"
        for f in self.workdir.glob("backend.db*"):
            f.unlink()
        e = self.env(DB_PATH=db, PROVISIONING_KEY=PROV_KEY, JWT_SECRET=JWT_SECRET, OPEN_RATE_LIMIT=10**7, **env)
        p = self.start("backend", [PY, "-m", "uvicorn", "backend.app:app", "--port", str(API_PORT), "--log-level", "warning"], e)
        wait_port(API_PORT)
        for _ in range(100):                     # așteaptă conexiunea MQTT a backend-ului
            try:
                if requests.get(API + "/health", timeout=1).json().get("mqtt"):
                    return p
            except requests.RequestException:
                pass
            time.sleep(0.1)
        raise TimeoutError("backend fără conexiune MQTT")

    def start_sim(self, name: str, *args, **env) -> subprocess.Popen:
        return self.start(name, [PY, "-m", "simulator.spot_simulator", *map(str, args)], self.env(**env))

    def start_gate(self, *args, **env) -> subprocess.Popen:
        return self.start("gate", [PY, "-m", "simulator.gate_simulator", *map(str, args)], self.env(**env))

    def close(self) -> None:
        for name in list(self.procs):
            self.stop(name, signal.SIGKILL, wait=False)
        for p in list(self.procs.values()):
            pass

    def __enter__(self): return self
    def __exit__(self, *a): self.close()


class Api:
    """Client minimal pentru backend: utilizatori, locuri, rezervări, comenzi."""
    def __init__(self):
        self.s = requests.Session()
        self.tok: dict[str, dict] = {}

    def user(self, name: str, role: str) -> dict:
        h = {"X-Provisioning-Key": PROV_KEY} if role == "owner" else {}
        self.s.post(API + "/auth/register", json={"username": name, "password": PASSWORD, "role": role}, headers=h)
        t = self.s.post(API + "/auth/login", json={"username": name, "password": PASSWORD}).json()["access_token"]
        self.tok[name] = {"Authorization": f"Bearer {t}"}
        return self.tok[name]

    def call(self, method: str, path: str, who: str, **kw):
        return self.s.request(method, API + path, headers=self.tok[who], timeout=10, **kw)

    def setup_reservation(self, spot: str, hours: float = 6) -> int:
        """Owner `own` listează `spot`; driver `drv` rezervă acum, pentru `hours`."""
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        self.call("POST", "/spots", "own", json={"id": spot})
        lid = self.call("POST", "/listings", "own", json={"spot_id": spot, "price_per_hour": 5,
                        "start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=hours + 1)).isoformat()}).json()["id"]
        r = self.call("POST", "/reservations", "drv", json={"listing_id": lid, "start": (now - timedelta(minutes=1)).isoformat(),
                                                           "end": (now + timedelta(hours=hours)).isoformat()})
        if r.status_code != 200:
            raise RuntimeError(f"rezervare eșuată: {r.status_code} {r.text}")
        return r.json()["id"]


class Recorder:
    """Abonat independent care înregistrează fiecare livrare pe `parking/spot/+/status` (adevărul de referință)."""
    def __init__(self, prefix: str = "", port: int = BROKER_PORT):
        self.prefix, self.lock = prefix, threading.Lock()
        self.deliveries: list[tuple[str, int, float, float]] = []      # (spot, seq, ts_sent, recv)
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"recorder-{time.time_ns()}")
        self.c.reconnect_delay_set(0.2, 2)
        self.c.on_connect = lambda c, *a: c.subscribe("parking/spot/+/status", qos=1)
        self.c.on_message = self._on_msg
        self.c.connect("127.0.0.1", port, keepalive=15); self.c.loop_start()

    def _on_msg(self, _c, _u, m):
        if m.retain:
            return                                                       # ignoră mesajele retained vechi
        recv = time.time()
        try:
            import json
            d = json.loads(m.payload)
            if d["spot_id"].startswith(self.prefix):
                with self.lock:
                    self.deliveries.append((d["spot_id"], d["seq"], d["ts"], recv))
        except (ValueError, KeyError):
            pass

    def snapshot(self) -> list[tuple[str, int, float, float]]:
        with self.lock:
            return list(self.deliveries)

    def close(self) -> None:
        self.c.loop_stop(); self.c.disconnect()


class Sampler(threading.Thread):
    """Eșantionează CPU% și RSS (MB) pentru un set de procese (psutil)."""
    def __init__(self, pids: dict[str, int], interval: float = 0.5):
        super().__init__(daemon=True)
        self.procs = {k: psutil.Process(v) for k, v in pids.items()}
        self.interval, self.stop_ev = interval, threading.Event()
        self.samples: list[dict] = []

    def run(self) -> None:
        for p in self.procs.values():
            p.cpu_percent(None)
        while not self.stop_ev.wait(self.interval):
            row = {"t": time.time()}
            for k, p in self.procs.items():
                try:
                    row[f"{k}_cpu"] = p.cpu_percent(None); row[f"{k}_rss_mb"] = p.memory_info().rss / 1e6
                except psutil.Error:
                    pass
            self.samples.append(row)

    def stop(self) -> list[dict]:
        self.stop_ev.set(); self.join(2)
        return self.samples


class ProxyRunner:
    """Rulează LossyProxy pe un thread cu loop asyncio propriu."""
    def __init__(self, loss: float, delay_ms: float = 0.0, seed: int = 0):
        from experiments.lossy_proxy import LossyProxy
        self.loop = asyncio.new_event_loop()
        self.proxy = LossyProxy(PROXY_PORT, BROKER_PORT, loss=loss, delay_ms=delay_ms, seed=seed)
        started = threading.Event()
        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(self.proxy.start()); started.set(); self.loop.run_forever()
        self.t = threading.Thread(target=run, daemon=True); self.t.start(); started.wait(5)

    def close(self) -> None:
        asyncio.run_coroutine_threadsafe(self.proxy.stop(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)
        time.sleep(0.2)        # lasă socket-urile să se elibereze înainte de reutilizarea portului
