"""Broker MQTT de dezvoltare (amqtt) pentru mașini fără Docker/Mosquitto. În producție: Mosquitto.

Mod implicit: anonim, port 1883 (dezvoltare rapidă).
SECURE=1: doar TLS pe 8883, autentificare cu parolă (argon2), ACL per rol - aceeași politică ca
mosquitto/acl.conf. Necesită `python tools/gen_security.py` rulat înainte (SECRETS_DIR, implicit ./secrets).
"""
import asyncio
import os
from pathlib import Path

from amqtt.broker import Broker

# Politica ACL (oglindește mosquitto/acl.conf): rol -> topicuri permise
PUBLISH_ACL = {
    "sensor": ["parking/spot/+/status", "parking/simulator/state"],
    "gate": ["parking/spot/+/ack"],
    "backend": ["parking/spot/+/cmd"],
}
SUBSCRIBE_ACL = {
    "gate": ["parking/spot/+/cmd"],
    "backend": ["parking/spot/+/status", "parking/spot/+/ack", "parking/simulator/state"],
}


def build_config(secure: bool, port: int | None = None, secrets_dir: str = "secrets") -> dict:
    if not secure:
        return {"listeners": {"default": {"type": "tcp", "bind": f"0.0.0.0:{port or 1883}"}},
                "sys_interval": 0, "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
                "topic-check": {"enabled": False}}
    sd = Path(secrets_dir)
    return {
        "listeners": {"default": {"type": "tcp", "bind": f"0.0.0.0:{port or 8883}", "ssl": True,
                                  "certfile": str(sd / "server.crt"), "keyfile": str(sd / "server.key")}},
        "sys_interval": 0,
        "auth": {"allow-anonymous": False, "password-file": str(sd / "mqtt.passwd.argon2"),
                 "plugins": ["auth_file"]},
        "topic-check": {"enabled": True, "plugins": ["topic_acl"], "publish-acl": PUBLISH_ACL,
                        "subscribe-acl": SUBSCRIBE_ACL, "receive-acl": SUBSCRIBE_ACL},
    }


async def main() -> None:
    secure = os.getenv("SECURE") == "1"
    broker = Broker(build_config(secure, int(os.environ["MQTT_PORT"]) if "MQTT_PORT" in os.environ else None,
                                 os.getenv("SECRETS_DIR", "secrets")))
    await broker.start()
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
