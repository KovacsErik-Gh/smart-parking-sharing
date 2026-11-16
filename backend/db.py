"""SQLite pentru date relaționale. Timpii sunt epoch UTC (REAL).

Concurență: WAL + o conexiune per thread (threading.local), `busy_timeout` pentru
scrieri concurente între thread-ul MQTT și thread-urile FastAPI. Fără lock global.
"""
from __future__ import annotations

import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','driver')));
CREATE TABLE IF NOT EXISTS spots(id TEXT PRIMARY KEY, owner TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS listings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, spot_id TEXT NOT NULL REFERENCES spots(id),
  start_ts REAL NOT NULL, end_ts REAL NOT NULL, price_per_hour REAL NOT NULL);
CREATE TABLE IF NOT EXISTS reservations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, listing_id INTEGER NOT NULL REFERENCES listings(id),
  spot_id TEXT NOT NULL, driver TEXT NOT NULL, start_ts REAL NOT NULL, end_ts REAL NOT NULL,
  price REAL NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_res_spot ON reservations(spot_id, status);
CREATE TABLE IF NOT EXISTS commands(
  cmd_id TEXT PRIMARY KEY, reservation_id INTEGER NOT NULL, spot_id TEXT NOT NULL,
  sent_ts REAL NOT NULL, last_try_ts REAL NOT NULL, ack_ts REAL, latency_ms REAL,
  status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 1, detail TEXT);
CREATE TABLE IF NOT EXISTS occupancy_log(spot_id TEXT NOT NULL, ts REAL NOT NULL, occupied INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS idx_occ ON occupancy_log(spot_id, ts);
"""


class Database:
    def __init__(self, path: str | None = None):
        self.path = path or os.getenv("DB_PATH", "parking.db")
        self._local = threading.local()
        self.conn().executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            # isolation_level=None: tranzacțiile le controlăm explicit (BEGIN IMMEDIATE)
            c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        return c

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self.conn().execute(sql, params)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn().execute(sql, params).fetchall()]

    def tx(self) -> "_Tx":
        return _Tx(self.conn())


class _Tx:
    """BEGIN IMMEDIATE: serializează verificarea de suprapunere + inserarea."""
    def __init__(self, c: sqlite3.Connection):
        self.c = c

    def __enter__(self) -> sqlite3.Connection:
        self.c.execute("BEGIN IMMEDIATE")
        return self.c

    def __exit__(self, exc_type, *_):
        self.c.execute("ROLLBACK" if exc_type else "COMMIT")
