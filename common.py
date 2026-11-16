"""Configurație comună și topicuri MQTT. Toate timpii sunt epoch UTC (secunde, float)."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

import paho.mqtt.client as mqtt

MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
STATUS_PERIOD_S = float(os.getenv("STATUS_PERIOD_S", "2"))   # heartbeat senzor
STALE_AFTER_S = float(os.getenv("STALE_AFTER_S", str(3 * STATUS_PERIOD_S)))  # fără mesaje => offline
ACK_TIMEOUT_S = float(os.getenv("ACK_TIMEOUT_S", "3"))        # așteptare ack înainte de retry
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "2"))           # trimitere inițială + 1 retry
CMD_MAX_AGE_S = float(os.getenv("CMD_MAX_AGE_S", "10"))      # bariera respinge comenzi mai vechi

TOPIC_STATUS = "parking/spot/{id}/status"
TOPIC_CMD = "parking/spot/{id}/cmd"
TOPIC_ACK = "parking/spot/{id}/ack"
TOPIC_SIM_STATE = "parking/simulator/state"
SUB_STATUS = "parking/spot/+/status"
SUB_CMD = "parking/spot/+/cmd"
SUB_ACK = "parking/spot/+/ack"


SPOT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"   # singurul format acceptat pentru id-uri de loc
_SPOT_ID_RE = re.compile(SPOT_ID_PATTERN)


def spot_id_from_topic(topic: str) -> str:
    sid = topic.split("/")[2]
    if not _SPOT_ID_RE.match(sid):
        raise ValueError(f"spot_id invalid în topic: {sid!r}")
    return sid


def now() -> float:
    return time.time()


def dumps(obj: dict[str, Any]) -> str:
    return json.dumps(obj, separators=(",", ":"))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {"ts": round(record.created, 3), "level": record.levelname,
               "node": record.name, "msg": record.getMessage()}
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def setup_logging(name: str) -> logging.Logger:
    """Logging structurat: LOG_FORMAT=json (implicit în Docker) sau text."""
    handler = logging.StreamHandler()
    if os.getenv("LOG_FORMAT", "text") == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    return logging.getLogger(name)


def make_client(client_id: str, will_topic: str | None = None, will_payload: str = "offline") -> mqtt.Client:
    """Client MQTT cu reconectare automată cu backoff (1s..30s).

    Securitate din mediu: MQTT_USER/MQTT_PASSWORD, MQTT_CA (calea către ca.crt => TLS activ).
    """
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    user = os.getenv("MQTT_USER")
    if user:   # parola: MQTT_PASSWORD sau MQTT_PASSWORD_<ROL> (din secrets/mqtt_users.env)
        client.username_pw_set(user, os.getenv("MQTT_PASSWORD") or os.getenv(f"MQTT_PASSWORD_{user.upper()}", ""))
    if os.getenv("MQTT_CA"):
        client.tls_set(ca_certs=os.environ["MQTT_CA"])      # verifică certificatul serverului (hostname inclus)
    client.reconnect_delay_set(min_delay=float(os.getenv("MQTT_RECONNECT_MIN_S", "1")), max_delay=30)
    if will_topic:
        client.will_set(will_topic, will_payload, qos=1, retain=True)
    return client


def connect_with_retry(client: mqtt.Client, log: logging.Logger) -> None:
    """Prima conectare: încearcă până reușește (brokerul poate porni mai târziu)."""
    delay = 1.0
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=15)
            return
        except OSError as exc:
            log.warning("broker indisponibil (%s), reîncerc în %.0fs", exc, delay)
            time.sleep(delay)
            delay = min(delay * 2, 30)
