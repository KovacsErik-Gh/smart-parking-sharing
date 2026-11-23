"""Backend FastAPI + abonat MQTT. Rulare: uvicorn backend.app:app (din rădăcina proiectului)."""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

import common
from pydantic import ValidationError

from backend import auth, logic
from backend.schemas import AckMsg, StatusMsg
from backend.db import Database
from backend.logic import RuleError, iso
from backend.status import StatusTracker, percentiles
from backend.timeseries import TimeseriesSink
from ml.predictor import OccupancyPredictor, suggest_windows

log = common.setup_logging("backend")
db: Database
tracker = StatusTracker()
ts_sink = TimeseriesSink()
open_limiter = auth.RateLimiter(int(os.getenv("OPEN_RATE_LIMIT", "5")), float(os.getenv("OPEN_RATE_WINDOW_S", "10")))
mqtt_client = None
predictor: OccupancyPredictor | None = None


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
    global db, predictor
    db = Database()
    auth.jwt_secret()
    predictor = OccupancyPredictor.load(os.getenv("MODEL_PATH", "models/occupancy.joblib"))
    if os.getenv("DISABLE_MQTT") != "1":
        start_mqtt()
        threading.Thread(target=watchdog_loop, daemon=True).start()
    yield


app = FastAPI(title="Smart Parking Sharing", lifespan=lifespan)


# ---------------- Modele ----------------
class Credentials(BaseModel):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{3,32}$")
    password: str = Field(min_length=8, max_length=128)


class Register(Credentials):
    role: str = Field(pattern="^(owner|driver)$")


class SpotIn(BaseModel):
    id: str = Field(pattern=common.SPOT_ID_PATTERN)


class ListingIn(BaseModel):
    spot_id: str = Field(pattern=common.SPOT_ID_PATTERN)
    start: datetime
    end: datetime
    price_per_hour: float = Field(ge=0, le=10000)


class ReservationIn(BaseModel):
    listing_id: int
    start: datetime
    end: datetime


def guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except RuleError as e:
        raise HTTPException(e.code, str(e))


def fmt(row: dict) -> dict:
    return {k: (iso(v) if k.endswith("_ts") and v is not None and k not in ("ack_ts", "sent_ts") else v)
            for k, v in row.items()}


# ---------------- Autentificare / autorizare ----------------
bearer = HTTPBearer(auto_error=False)


def current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    """Identitatea vine EXCLUSIV din JWT (nu din body/query)."""
    if cred is None:
        raise HTTPException(401, "lipsește tokenul", headers={"WWW-Authenticate": "Bearer"})
    try:
        return auth.decode_token(cred.credentials)
    except jwt.InvalidTokenError:
        raise HTTPException(401, "token invalid sau expirat", headers={"WWW-Authenticate": "Bearer"})


def require_role(role: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] != role:
            raise HTTPException(403, f"necesită rolul {role}")
        return user
    return dep


owner_only, driver_only = require_role("owner"), require_role("driver")


@app.post("/auth/register", status_code=201)
def register(r: Register, x_provisioning_key: str | None = Header(None)):
    """Șoferii se pot înregistra liber. Conturile `owner` (care leagă locuri de un proprietar) se creează
    doar cu cheia de provizionare (PROVISIONING_KEY); dacă nu e setată, înregistrarea de owner e dezactivată."""
    if r.role == "owner":
        expected = os.getenv("PROVISIONING_KEY", "")
        if not expected or not x_provisioning_key or not hmac.compare_digest(x_provisioning_key, expected):
            raise HTTPException(403, "crearea de conturi owner necesită cheia de provizionare")
    try:
        db.execute("INSERT INTO users VALUES(?,?,?)", (r.username, auth.hash_password(r.password), r.role))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "utilizator existent")
    return {"username": r.username, "role": r.role}


@app.post("/auth/login")
def login(c: Credentials):
    rows = db.query("SELECT * FROM users WHERE username=?", (c.username,))
    ok = auth.verify_password(c.password, rows[0]["pw_hash"] if rows else auth._DUMMY_HASH)
    if not rows or not ok:
        raise HTTPException(401, "credențiale invalide")
    return {"access_token": auth.create_token(c.username, rows[0]["role"]), "token_type": "bearer",
            "role": rows[0]["role"], "expires_in": auth.TOKEN_TTL_S}


# ---------------- Endpoint-uri ----------------
@app.get("/health")
def health():
    return {"ok": True, "mqtt": bool(mqtt_client and mqtt_client.is_connected())}


@app.post("/spots")
def add_spot(s: SpotIn, user: dict = Depends(owner_only)):
    return guard(logic.create_spot, db, s.id, user["sub"])


@app.get("/spots")
def list_spots(user: dict = Depends(current_user)):
    """Proprietarul vede doar locurile lui; șoferul vede toate locurile (pentru a rezerva)."""
    if user["role"] == "owner":
        rows = db.query("SELECT * FROM spots WHERE owner=? ORDER BY id", (user["sub"],))
    else:
        rows = db.query("SELECT * FROM spots ORDER BY id")
    return [{**s, "state": tracker.state_of(s["id"]), **tracker.snapshot(s["id"])} for s in rows]


@app.post("/listings")
def add_listing(l: ListingIn, user: dict = Depends(owner_only)):
    return fmt(guard(logic.create_listing, db, l.spot_id, utc(l.start), utc(l.end), l.price_per_hour, user["sub"]))


@app.get("/listings")
def list_listings(spot_id: str | None = None, user: dict = Depends(current_user)):
    q, p = "SELECT l.* FROM listings l JOIN spots s ON s.id=l.spot_id WHERE 1=1", []
    if user["role"] == "owner":
        q += " AND s.owner=?"; p.append(user["sub"])
    if spot_id:
        q += " AND l.spot_id=?"; p.append(spot_id)
    now = common.now()
    # intervalele deja rezervate pe fiecare loc (de oricine), fără a expune cine
    busy: dict[str, list] = {}
    for r in db.query("SELECT spot_id, start_ts, end_ts FROM reservations WHERE status='active' AND end_ts>? "
                      "ORDER BY start_ts", (now,)):
        busy.setdefault(r["spot_id"], []).append({"start_ts": iso(r["start_ts"]), "end_ts": iso(r["end_ts"])})
    return [{**fmt(r), "busy": busy.get(r["spot_id"], [])}
            for r in db.query(q + " ORDER BY l.start_ts", tuple(p))]


@app.post("/reservations")
def reserve(r: ReservationIn, user: dict = Depends(driver_only)):
    res = guard(logic.create_reservation, db, r.listing_id, user["sub"], utc(r.start), utc(r.end),
                spot_state=tracker.state_of)
    ts_sink.reservation(res["spot_id"], res["price"], res["created_ts"])
    return fmt(res)


@app.get("/reservations")
def list_reservations(user: dict = Depends(current_user)):
    if user["role"] == "driver":
        rows = db.query("SELECT * FROM reservations WHERE driver=? ORDER BY start_ts", (user["sub"],))
    else:
        rows = db.query("SELECT r.* FROM reservations r JOIN spots s ON s.id=r.spot_id WHERE s.owner=? "
                        "ORDER BY r.start_ts", (user["sub"],))
    return [fmt(r) for r in rows]


@app.delete("/reservations/{rid}")
def cancel(rid: int, user: dict = Depends(driver_only)):
    return fmt(guard(logic.cancel_reservation, db, rid, user["sub"]))


@app.post("/reservations/{rid}/open")
def open_gate(rid: int, request: Request, user: dict = Depends(driver_only)):
    if not open_limiter.allow(user["sub"]):
        raise HTTPException(429, "prea multe cereri de deschidere; încearcă mai târziu",
                            headers={"Retry-After": str(int(open_limiter.window))})
    res = guard(logic.authorize_open, db, rid, user["sub"])
    cmd = logic.new_command(db, rid, res["spot_id"])
    publish_cmd(res["spot_id"], cmd)
    log.info("cmd %s trimisă spre %s (user=%s)", cmd["cmd_id"], res["spot_id"], user["sub"])
    return {"cmd_id": cmd["cmd_id"], "status": "pending"}


def _visible_commands(user: dict, extra: str = "", params: tuple = (), limit: int = 50) -> list[dict]:
    if user["role"] == "driver":
        q = "SELECT c.* FROM commands c JOIN reservations r ON r.id=c.reservation_id WHERE r.driver=?"
    else:
        q = "SELECT c.* FROM commands c JOIN spots s ON s.id=c.spot_id WHERE s.owner=?"
    return db.query(f"{q} {extra} ORDER BY c.sent_ts DESC LIMIT ?", (user["sub"], *params, limit))


@app.get("/commands/{cmd_id}")
def get_command(cmd_id: str, user: dict = Depends(current_user)):
    rows = _visible_commands(user, "AND c.cmd_id=?", (cmd_id,), 1)
    if not rows:
        raise HTTPException(404, "comandă inexistentă")     # 404 și pentru comenzile altora (nu divulgăm existența)
    return rows[0]


@app.get("/commands")
def list_commands(limit: int = 50, user: dict = Depends(current_user)):
    return _visible_commands(user, limit=min(max(limit, 1), 500))


@app.get("/stats")
def stats(_user: dict = Depends(current_user)):
    cmd_lat = [r["latency_ms"] for r in db.query("SELECT latency_ms FROM commands WHERE latency_ms IS NOT NULL")]
    states = [tracker.state_of(s["id"]) for s in db.query("SELECT id FROM spots")]
    return {"sensor_latency_ms": percentiles(tracker.latency_values()),
            "cmd_ack_latency_ms": percentiles(cmd_lat),
            "messages": {**tracker.loss_totals(), "invalid": invalid_messages},
            "commands": {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM commands GROUP BY status")},
            "occupancy": {k: states.count(k) for k in ("free", "occupied", "unknown")},
            "simulator_online": tracker.simulator_online}


@app.get("/spots/{spot_id}/forecast")
def forecast(spot_id: str, hours: int = 24, threshold: float = 0.3, user: dict = Depends(owner_only)):
    """Probabilitatea de ocupare în următoarele ore + intervale sugerate pentru listare (doar proprietarul locului)."""
    rows = db.query("SELECT owner FROM spots WHERE id=?", (spot_id,))
    if not rows or rows[0]["owner"] != user["sub"]:
        raise HTTPException(404, "loc inexistent")          # nu divulgăm existența locurilor altora
    if predictor is None:
        raise HTTPException(503, "model neantrenat: rulează `python -m ml.train`")
    events = [(r["ts"], r["occupied"]) for r in db.query(
        "SELECT ts, occupied FROM occupancy_log WHERE spot_id=? ORDER BY ts", (spot_id,))]
    out = predictor.forecast(spot_id, events, common.now(), hours=min(max(hours, 1), 24))
    times, probs = out.pop("_times"), out.pop("_probs")
    out["suggested_windows"] = suggest_windows(times, probs, threshold)
    out["threshold"] = threshold
    return out
