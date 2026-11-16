"""Configurație comună și topicuri MQTT. Toate timpii sunt epoch UTC (secunde, float)."""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import paho.mqtt.client as mqtt

MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
STATUS_PERIOD_S = float(os.getenv("STATUS_PERIOD_S", "2"))   # heartbeat senzor
STALE_AFTER_S = float(os.getenv("STALE_AFTER_S", str(3 * STATUS_PERIOD_S)))  # fără mesaje => offline
CMD_MAX_AGE_S = float(os.getenv("CMD_MAX_AGE_S", "10"))      # bariera respinge comenzi mai vechi

TOPIC_STATUS = "parking/spot/{id}/status"
TOPIC_CMD = "parking/spot/{id}/cmd"
TOPIC_ACK = "parking/spot/{id}/ack"
TOPIC_SIM_STATE = "parking/simulator/state"
SUB_STATUS = "parking/spot/+/status"
SUB_CMD = "parking/spot/+/cmd"
SUB_ACK = "parking/spot/+/ack"


def spot_id_from_topic(topic: str) -> str:
    return topic.split("/")[2]


def now() -> float:
    return time.time()


def dumps(obj: dict[str, Any]) -> str:
    return json.dumps(obj, separators=(",", ":"))


def setup_logging(name: str) -> logging.Logger:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return logging.getLogger(name)


def make_client(client_id: str, will_topic: str | None = None, will_payload: str = "offline") -> mqtt.Client:
    """Client MQTT cu reconectare automată cu backoff (1s..30s)."""
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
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
