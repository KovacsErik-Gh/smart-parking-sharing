"""Proxy-ul cu pierderi: QoS0 pierde mesaje, QoS1 le recuperează prin retransmitere la reconectare."""
import asyncio
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

from experiments.lossy_proxy import LossyProxy

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def run_scenario(qos: int, loss: float, n: int = 25) -> tuple[int, int, int]:
    """Întoarce (livrate la abonat, confirmate PUBACK la editor, pachete aruncate de proxy)."""
    bport, pport = free_port(), free_port()
    broker = subprocess.Popen([sys.executable, str(ROOT / "tools/dev_broker.py")], cwd=ROOT,
                              env={"MQTT_PORT": str(bport), "PATH": "/usr/bin"}, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", bport), timeout=0.2).close(); break
        except OSError:
            time.sleep(0.1)
    loop = asyncio.new_event_loop()
    proxy = LossyProxy(pport, bport, loss=loss, seed=7)
    threading.Thread(target=lambda: (asyncio.set_event_loop(loop), loop.run_until_complete(proxy.start()),
                                     loop.run_forever()), daemon=True).start()
    time.sleep(0.5)
    got = set()
    sub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    sub.on_message = lambda c, u, m: got.add(int(m.payload))
    sub.connect("127.0.0.1", bport); sub.subscribe("t/x", qos=1); sub.loop_start(); time.sleep(0.5)
    pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pub")
    pub.reconnect_delay_set(0.05, 0.5)
    pub.max_inflight_messages_set(1)   # fereastră mică: altfel retransmiterea în rafală intră în livelock
    pub.connect("127.0.0.1", pport); pub.loop_start()
    acked: set[int] = set()
    pub.on_publish = lambda c, u, mid, *a: acked.add(mid)   # PublishInfo.is_published() aruncă excepție când e deconectat
    for i in range(n):
        pub.publish("t/x", str(i), qos=qos); time.sleep(0.01)
    deadline = time.time() + 45
    while qos == 1 and time.time() < deadline and len(acked) < n:
        time.sleep(0.1)
    time.sleep(1)
    for c in (pub, sub):
        c.loop_stop(); c.disconnect()
    loop.call_soon_threadsafe(loop.stop); broker.terminate(); broker.wait(5)
    return len(got), len(acked), proxy.dropped


def test_qos0_loses_qos1_is_acknowledged():
    """QoS0: pachetele aruncate sunt pierdute definitiv. QoS1: toate mesajele ajung confirmate (PUBACK) prin
    retransmitere la reconectare. Livrarea la abonat poate fi sub 100% pe brokerul de dev amqtt, care confirmă
    înainte să ruteze (vezi experiments/README); de aceea testul verifică doar contractul clientului."""
    got0, _, dropped0 = run_scenario(qos=0, loss=0.2)
    got1, acked1, dropped1 = run_scenario(qos=1, loss=0.2)
    assert dropped0 > 0 and dropped1 > 0                    # proxy-ul chiar a aruncat pachete
    assert got0 < 25                                       # QoS0: pierderi
    assert acked1 == 25                                    # QoS1: toate confirmate de broker (retransmitere)
    assert got1 > 0
