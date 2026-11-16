"""Broker MQTT de dezvoltare (amqtt) pentru mașini fără Docker/Mosquitto. În producție: Mosquitto."""
import asyncio
import os

from amqtt.broker import Broker

PORT = int(os.getenv("MQTT_PORT", "1883"))
CONFIG = {
    "listeners": {"default": {"type": "tcp", "bind": f"0.0.0.0:{PORT}"}},
    "sys_interval": 0,
    "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
    "topic-check": {"enabled": False},
}


async def main() -> None:
    broker = Broker(CONFIG)
    await broker.start()
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
