"""Backend FastAPI + abonat MQTT. Rulare: uvicorn backend.app:app (din rădăcina proiectului)."""
from __future__ import annotations

import json
import os
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, field_validator

import common
from backend import logic
from backend.db import Database
from backend.logic import RuleError, iso
from backend.status import StatusTracker, percentiles

log = common.setup_logging("backend")
db: Database
tracker = StatusTracker()
mqtt_client = None


def utc(v: datetime) -> float:
    """Datetime fără fus orar e interpretat ca UTC; în DB stocăm epoch UTC."""
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp()


# ---------------- MQTT ----------------
def on_connect(client, _ud, _flags, rc, _props=None):
    log.info("MQTT conectat (rc=%s)", rc)
    client.subscribe([(common.SUB_STATUS, 1), (common.SUB_ACK, 1), (common.TOPIC_SIM_STATE, 1)])


def on_message(_client, _ud, m):
    recv = common.now()
    try:
        if m.topic == common.TOPIC_SIM_STATE:
            tracker.simulator_online = m.payload.decode() == "online"
            return
        data = json.loads(m.payload)
        spot_id = common.spot_id_from_topic(m.topic)
        if m.topic.endswith("/status"):
            changed = tracker.update(spot_id, int(data["seq"]), float(data["ts"]),
                                     bool(data["occupied"]), recv, retained=m.retain)
            if changed:
                db.execute("INSERT INTO occupancy_log VALUES(?,?,?)",
                           (spot_id, float(data["ts"]), int(bool(data["occupied"]))))
        elif m.topic.endswith("/ack"):
            logic.record_ack(db, str(data["cmd_id"]), float(data["ts"]), str(data.get("status", "")), recv)
    except Exception as exc:      # un mesaj prost nu trebuie să dărâme backend-ul
        log.warning("mesaj invalid pe %s: %s (%r)", m.topic, exc, m.payload[:100])


def start_mqtt() -> None:
    global mqtt_client
    mqtt_client = common.make_client("backend")
    mqtt_client.on_connect, mqtt_client.on_message = on_connect, on_message
    threading.Thread(target=lambda: (common.connect_with_retry(mqtt_client, log), mqtt_client.loop_forever(
        retry_first_connection=True)), daemon=True).start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global db
    db = Database()
    if os.getenv("DISABLE_MQTT") != "1":
        start_mqtt()
    yield


app = FastAPI(title="Smart Parking Sharing", lifespan=lifespan)


# ---------------- Modele ----------------
class SpotIn(BaseModel):
    id: str
    owner: str


class ListingIn(BaseModel):
    spot_id: str
    start: datetime
    end: datetime
    price_per_hour: float


class ReservationIn(BaseModel):
    listing_id: int
    driver: str
    start: datetime
    end: datetime


class OpenIn(BaseModel):
    driver: str


def guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except RuleError as e:
        raise HTTPException(e.code, str(e))


def fmt(row: dict) -> dict:
    return {k: (iso(v) if k.endswith("_ts") and v is not None and k not in ("ack_ts", "sent_ts") else v)
            for k, v in row.items()}


# ---------------- Endpoint-uri ----------------
@app.get("/health")
def health():
    return {"ok": True, "mqtt": bool(mqtt_client and mqtt_client.is_connected())}


@app.post("/spots")
def add_spot(s: SpotIn):
    return guard(logic.create_spot, db, s.id, s.owner)


@app.get("/spots")
def list_spots():
    out = []
    for s in db.query("SELECT * FROM spots ORDER BY id"):
        out.append({**s, "state": tracker.state_of(s["id"]), **tracker.snapshot(s["id"])})
    return out


@app.post("/listings")
def add_listing(l: ListingIn):
    return fmt(guard(logic.create_listing, db, l.spot_id, utc(l.start), utc(l.end), l.price_per_hour))


@app.get("/listings")
def list_listings(spot_id: str | None = None):
    q, p = "SELECT * FROM listings", ()
    if spot_id:
        q, p = q + " WHERE spot_id=?", (spot_id,)
    return [fmt(r) for r in db.query(q + " ORDER BY start_ts", p)]


@app.post("/reservations")
def reserve(r: ReservationIn):
    return fmt(guard(logic.create_reservation, db, r.listing_id, r.driver, utc(r.start), utc(r.end)))


@app.get("/reservations")
def list_reservations(driver: str | None = None):
    q, p = "SELECT * FROM reservations", ()
    if driver:
        q, p = q + " WHERE driver=?", (driver,)
    return [fmt(r) for r in db.query(q + " ORDER BY start_ts", p)]


@app.delete("/reservations/{rid}")
def cancel(rid: int):
    return fmt(guard(logic.cancel_reservation, db, rid))


@app.post("/reservations/{rid}/open")
def open_gate(rid: int, body: OpenIn):
    res = guard(logic.authorize_open, db, rid, body.driver)
    cmd = logic.new_command(db, rid, res["spot_id"])
    info = mqtt_client.publish(common.TOPIC_CMD.format(id=res["spot_id"]), common.dumps(cmd), qos=1)
    log.info("cmd %s trimisă spre %s (mid=%s)", cmd["cmd_id"], res["spot_id"], info.mid)
    return {"cmd_id": cmd["cmd_id"], "status": "pending"}


@app.get("/commands/{cmd_id}")
def get_command(cmd_id: str):
    rows = db.query("SELECT * FROM commands WHERE cmd_id=?", (cmd_id,))
    if not rows:
        raise HTTPException(404, "comandă inexistentă")
    return rows[0]


@app.get("/commands")
def list_commands(limit: int = 50):
    return db.query("SELECT * FROM commands ORDER BY sent_ts DESC LIMIT ?", (limit,))


@app.get("/stats")
def stats():
    cmd_lat = [r["latency_ms"] for r in db.query("SELECT latency_ms FROM commands WHERE latency_ms IS NOT NULL")]
    states = [tracker.state_of(s["id"]) for s in db.query("SELECT id FROM spots")]
    return {"sensor_latency_ms": percentiles(tracker.latency_values()),
            "cmd_ack_latency_ms": percentiles(cmd_lat),
            "messages": tracker.loss_totals(),
            "occupancy": {k: states.count(k) for k in ("free", "occupied", "unknown")},
            "simulator_online": tracker.simulator_online}
