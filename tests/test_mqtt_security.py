"""Brokerul securizat (TLS + parole + ACL) refuză anonimii, conexiunile fără TLS și acțiunile în afara rolului.

Rulează `tools/dev_broker.py` cu SECURE=1 (amqtt) pe un port liber, cu certificate generate în tmp.
Aceeași politică e scrisă pentru Mosquitto în mosquitto/ (netestată local: fără Docker/mosquitto).
"""
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    sec = tmp_path_factory.mktemp("secrets")
    subprocess.run([sys.executable, str(ROOT / "tools/gen_security.py"), "--out", str(sec)], check=True, cwd=ROOT)
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(ROOT / "tools/dev_broker.py")], cwd=ROOT,
                            env={**os.environ, "SECURE": "1", "MQTT_PORT": str(port), "SECRETS_DIR": str(sec)},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close(); break
        except OSError:
            time.sleep(0.1)
    pw = dict(l.strip().split("=", 1) for l in (sec / "mqtt_users.env").read_text().splitlines())
    yield {"port": port, "ca": str(sec / "ca.crt"),
           "pw": {r.lower().removeprefix("mqtt_password_"): v for r, v in pw.items()}}
    proc.terminate(); proc.wait(5)


def connect(b, user=None, password=None, tls=True, wait=3.0):
    """Întoarce (client, rc) unde rc=0 înseamnă conectat; None dacă nu s-a conectat în `wait` secunde."""
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if user:
        c.username_pw_set(user, password)
    if tls:
        c.tls_set(ca_certs=b["ca"])
    result, ev = {}, threading.Event()
    def on_connect(_c, _u, _f, rc, _p=None):
        result["rc"] = rc.value if hasattr(rc, "value") else rc; ev.set()
    c.on_connect = on_connect
    try:
        c.connect("localhost", b["port"], keepalive=10)
    except (OSError, Exception):
        return c, None
    c.loop_start()
    ev.wait(wait)
    return c, result.get("rc")


def stop(c):
    c.loop_stop(); c.disconnect()


def test_anonymous_refused(broker):
    c, rc = connect(broker)                       # TLS, dar fără user/parolă
    stop(c); assert rc != 0


def test_wrong_password_refused(broker):
    c, rc = connect(broker, "sensor", "parola-gresita")
    stop(c); assert rc != 0


def test_plaintext_refused(broker):
    c, rc = connect(broker, "sensor", broker["pw"]["sensor"], tls=False, wait=2)   # fără TLS, credențiale corecte
    stop(c); assert rc is None or rc != 0


def test_valid_credentials_over_tls(broker):
    c, rc = connect(broker, "sensor", broker["pw"]["sensor"])
    stop(c); assert rc == 0


def collect(broker, user, topic):
    """Abonat care adună mesajele primite pe `topic`."""
    got = []
    c, rc = connect(broker, user, broker["pw"][user]); assert rc == 0
    c.on_message = lambda _c, _u, m: got.append(m.payload)
    c.subscribe(topic, qos=1); time.sleep(0.5)
    return c, got


def test_acl_roles(broker):
    backend, seen_status = collect(broker, "backend", "parking/spot/+/status")
    gate, seen_cmd = collect(broker, "gate", "parking/spot/+/cmd")
    sensor, _ = connect(broker, "sensor", broker["pw"]["sensor"])
    gate_pub, _ = connect(broker, "gate", broker["pw"]["gate"])
    # sensor poate publica status, NU poate emite comenzi (nu poate deschide bariera)
    sensor.publish("parking/spot/A001/status", b"ok", qos=1).wait_for_publish(2)
    sensor.publish("parking/spot/A001/cmd", b"open-forged", qos=1).wait_for_publish(2)
    # bariera nu poate falsifica status (spoofing de senzor)
    gate_pub.publish("parking/spot/A001/status", b"spoofed-by-gate", qos=1).wait_for_publish(2)
    time.sleep(1)
    assert seen_status == [b"ok"]
    assert seen_cmd == []
    for c in (backend, gate, sensor, gate_pub):
        stop(c)


def test_sensor_cannot_subscribe_to_commands(broker):
    got, ev = {}, threading.Event()
    c, rc = connect(broker, "sensor", broker["pw"]["sensor"]); assert rc == 0
    def on_sub(_c, _u, _mid, reasons, _p=None):
        got["codes"] = [r.value if hasattr(r, "value") else r for r in reasons]; ev.set()
    c.on_subscribe = on_sub
    c.subscribe("parking/spot/+/cmd", qos=1); ev.wait(3)
    stop(c)
    assert got.get("codes") and got["codes"][0] >= 0x80      # SUBACK: refuzat
