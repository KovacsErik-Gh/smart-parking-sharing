"""Logica de business: listări, rezervări, comenzi. Independentă de FastAPI (ușor de testat)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import common
from backend.db import Database


class RuleError(Exception):
    """Încălcare a unei reguli de business; `code` se mapează pe un status HTTP."""
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def iso(ts: float | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat()


def create_spot(db: Database, spot_id: str, owner: str) -> dict:
    db.execute("INSERT OR IGNORE INTO spots(id, owner) VALUES(?,?)", (spot_id, owner))
    row = db.query("SELECT * FROM spots WHERE id=?", (spot_id,))[0]
    if row["owner"] != owner:
        raise RuleError("locul aparține altui proprietar", 403)
    return row


def create_listing(db: Database, spot_id: str, start: float, end: float, price: float,
                   owner: str | None = None) -> dict:
    spot = db.query("SELECT * FROM spots WHERE id=?", (spot_id,))
    if not spot:
        raise RuleError("loc inexistent", 404)
    if owner is not None and spot[0]["owner"] != owner:
        raise RuleError("nu ești proprietarul locului", 403)
    if end <= start or price < 0:
        raise RuleError("interval sau preț invalid")
    cur = db.execute("INSERT INTO listings(spot_id,start_ts,end_ts,price_per_hour) VALUES(?,?,?,?)",
                     (spot_id, start, end, price))
    return db.query("SELECT * FROM listings WHERE id=?", (cur.lastrowid,))[0]


def create_reservation(db: Database, listing_id: int, driver: str, start: float, end: float,
                       now: float | None = None, spot_state=None) -> dict:
    """`spot_state(spot_id) -> 'free'|'occupied'|'unknown'`: un loc necunoscut nu se rezervă automat."""
    now = now or common.now()
    if end <= start:
        raise RuleError("interval invalid")
    if end <= now:
        raise RuleError("intervalul e în trecut")
    with db.tx() as c:   # BEGIN IMMEDIATE: verificare + inserare atomice
        rows = c.execute("SELECT * FROM listings WHERE id=?", (listing_id,)).fetchall()
        if not rows:
            raise RuleError("listare inexistentă", 404)
        lst = rows[0]
        if spot_state is not None and spot_state(lst["spot_id"]) == "unknown":
            raise RuleError("senzor offline: starea locului e necunoscută", 409)
        if start < lst["start_ts"] or end > lst["end_ts"]:
            raise RuleError("în afara intervalului listat", 409)
        overlap = c.execute(
            "SELECT 1 FROM reservations WHERE spot_id=? AND status='active' AND start_ts<? AND end_ts>?",
            (lst["spot_id"], end, start)).fetchone()
        if overlap:
            raise RuleError("suprapunere cu o altă rezervare", 409)
        price = round((end - start) / 3600 * lst["price_per_hour"], 2)
        cur = c.execute(
            "INSERT INTO reservations(listing_id,spot_id,driver,start_ts,end_ts,price,created_ts) VALUES(?,?,?,?,?,?,?)",
            (listing_id, lst["spot_id"], driver, start, end, price, now))
        rid = cur.lastrowid
    return db.query("SELECT * FROM reservations WHERE id=?", (rid,))[0]


def cancel_reservation(db: Database, rid: int, driver: str | None = None) -> dict:
    res = get_reservation(db, rid)
    if driver is not None and res["driver"] != driver:
        raise RuleError("rezervarea nu îți aparține", 403)
    db.execute("UPDATE reservations SET status='cancelled' WHERE id=? AND status='active'", (rid,))
    return get_reservation(db, rid)


def get_reservation(db: Database, rid: int) -> dict:
    rows = db.query("SELECT * FROM reservations WHERE id=?", (rid,))
    if not rows:
        raise RuleError("rezervare inexistentă", 404)
    return rows[0]


def authorize_open(db: Database, rid: int, driver: str | None, now: float | None = None) -> dict:
    """Deschiderea e permisă doar pentru rezervarea activă, a șoferului, în intervalul ei."""
    now = now or common.now()
    res = get_reservation(db, rid)
    if driver is not None and res["driver"] != driver:
        raise RuleError("rezervarea nu îți aparține", 403)
    if res["status"] != "active":
        raise RuleError("rezervare anulată", 409)
    if not (res["start_ts"] <= now < res["end_ts"]):
        raise RuleError("rezervarea nu este activă în acest moment", 403)
    return res


def new_command(db: Database, reservation_id: int, spot_id: str, now: float | None = None) -> dict:
    cmd = {"cmd_id": uuid.uuid4().hex, "action": "open", "ts": now or common.now(),
           "spot_id": spot_id, "reservation_id": reservation_id}
    db.execute("INSERT INTO commands(cmd_id,reservation_id,spot_id,sent_ts,last_try_ts) VALUES(?,?,?,?,?)",
               (cmd["cmd_id"], reservation_id, spot_id, cmd["ts"], cmd["ts"]))
    return cmd


def record_ack(db: Database, cmd_id: str, ack_ts: float, status: str, recv_ts: float) -> bool:
    """Marchează comanda confirmată. Idempotent: un al doilea ack nu o modifică."""
    cur = db.execute(
        "UPDATE commands SET ack_ts=?, latency_ms=(?-sent_ts)*1000, status='acked', detail=? "
        "WHERE cmd_id=? AND status IN ('pending','failed')", (ack_ts, recv_ts, status, cmd_id))
    return cur.rowcount > 0


def process_timeouts(db: Database, publish, now: float | None = None,
                     timeout: float | None = None, max_attempts: int | None = None) -> dict:
    """Retrimite (cu ACELAȘI cmd_id => idempotent la barieră) comenzile fără ack; după
    `max_attempts` încercări le marchează `failed`. `publish(spot_id, payload_dict)`."""
    now = now or common.now()
    timeout = common.ACK_TIMEOUT_S if timeout is None else timeout
    max_attempts = max_attempts or common.MAX_ATTEMPTS
    out = {"retried": 0, "failed": 0}
    for c in db.query("SELECT * FROM commands WHERE status='pending' AND last_try_ts<=?", (now - timeout,)):
        if c["attempts"] >= max_attempts:
            db.execute("UPDATE commands SET status='failed', detail='no ack' WHERE cmd_id=?", (c["cmd_id"],))
            out["failed"] += 1
        else:
            payload = {"cmd_id": c["cmd_id"], "action": "open", "ts": now,
                       "spot_id": c["spot_id"], "reservation_id": c["reservation_id"]}
            publish(c["spot_id"], payload)
            db.execute("UPDATE commands SET attempts=attempts+1, last_try_ts=? WHERE cmd_id=?", (now, c["cmd_id"]))
            out["retried"] += 1
    return out
