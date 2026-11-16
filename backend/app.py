"""Backend FastAPI + abonat MQTT. Rulare: uvicorn backend.app:app (din rădăcina proiectului)."""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, field_validator

import common
from pydantic import ValidationError

from backend import logic
from backend.schemas import AckMsg, StatusMsg
from backend.db import Database
from backend.logic import RuleError, iso
from backend.status import StatusTracker, percentiles
from backend.timeseries import TimeseriesSink

log = common.setup_logging("backend")
db: Database
tracker = StatusTracker()
ts_sink = TimeseriesSink()
mqtt_client = None


def utc(v: datetime) -> float:
    """Datetime fără fus orar e interpretat ca UTC; în DB stocăm epoch UTC."""
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).timestamp()


# ---------------- MQTT ----------------
def on_connect(client, _ud, _flags, rc, _props=None):
    log.info("MQTT conectat (rc=%s)", rc)
    client.subscribe([(common.SUB_STATUS, 1), (common.SUB_ACK, 1), (common.TOPIC_SIM_STATE, 1)])


invalid_messages = 0


def on_message(_client, _ud, m):
    global invalid_messages
    recv = common.now()
    try:
        if m.topic == common.TOPIC_SIM_STATE:
            tracker.simulator_online = m.payload.decode() == "online"
            return
        spot_id = common.spot_id_from_topic(m.topic)
        if m.topic.endswith("/status"):
            msg = StatusMsg.model_validate_json(m.payload)
            if msg.spot_id != spot_id:
                raise ValueError("spot_id din payload diferă de cel din topic")
            changed = tracker.update(spot_id, msg.seq, msg.ts, msg.occupied, recv, retained=m.retain)
            if changed:
                db.execute("INSERT INTO occupancy_log VALUES(?,?,?)", (spot_id, msg.ts, int(msg.occupied)))
            ts_sink.status(spot_id, msg.seq, msg.ts, msg.occupied, recv, m.retain, tracker)
        elif m.topic.endswith("/ack"):
            ack = AckMsg.model_validate_json(m.payload)
            if logic.record_ack(db, ack.cmd_id, ack.ts, ack.status, recv):
                row = db.query("SELECT latency_ms FROM commands WHERE cmd_id=?", (ack.cmd_id,))[0]
                ts_sink.command(spot_id, row["latency_ms"], recv)
    except (ValidationError, ValueError, UnicodeDecodeError) as exc:   # mesaj prost: log + contor
        invalid_messages += 1
        log.warning("payload invalid pe %s: %s | %r", m.topic, str(exc).replace("\n", " ")[:200], m.payload[:100])
    except Exception:             # orice altă eroare nu are voie să dărâme thread-ul MQTT
        log.exception("eroare la procesarea mesajului de pe %s", m.topic)


def publish_cmd(spot_id: str, payload: dict):
    return mqtt_client.publish(common.TOPIC_CMD.format(id=spot_id), common.dumps(payload), qos=1)


def watchdog_loop() -> None:
    """Retry o dată pentru comenzile fără ack, apoi `failed`."""
    while True:
        time.sleep(0.5)
        try:
            r = logic.process_timeouts(db, publish_cmd)
            if r["retried"] or r["failed"]:
                log.warning("watchdog comenzi: %s", r)
        except Exception:
            log.exception("watchdog")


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
        threading.Thread(target=watchdog_loop, daemon=True).start()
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
    res = guard(logic.create_reservation, db, r.listing_id, r.driver, utc(r.start), utc(r.end),
                spot_state=tracker.state_of)
    ts_sink.reservation(res["spot_id"], res["price"], res["created_ts"])
    return fmt(res)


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
    publish_cmd(res["spot_id"], cmd)
    log.info("cmd %s trimisă spre %s", cmd["cmd_id"], res["spot_id"])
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
            "messages": {**tracker.loss_totals(), "invalid": invalid_messages},
            "commands": {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM commands GROUP BY status")},
            "occupancy": {k: states.count(k) for k in ("free", "occupied", "unknown")},
            "simulator_online": tracker.simulator_online}
