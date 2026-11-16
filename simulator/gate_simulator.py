"""Bariera simulată: primește `cmd`, trimite `ack`. Idempotentă și respinge comenzi vechi."""
from __future__ import annotations

import argparse
import json
import random
import time

import common


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fail", type=float, default=0.0, help="probabilitatea ca actuatorul să nu răspundă")
    ap.add_argument("--delay", type=float, default=0.2, help="durata simulată a deschiderii (s)")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    log = common.setup_logging("gate_sim")
    rng = random.Random(args.seed)
    seen: dict[str, float] = {}      # cmd_id -> ts ack (pentru idempotență)

    def ack(client, spot_id: str, cmd_id: str, status: str) -> None:
        msg = {"spot_id": spot_id, "cmd_id": cmd_id, "ts": common.now(), "status": status}
        client.publish(common.TOPIC_ACK.format(id=spot_id), common.dumps(msg), qos=1)

    def on_message(client, _ud, m):
        try:
            cmd = json.loads(m.payload)
            cmd_id, ts = str(cmd["cmd_id"]), float(cmd["ts"])
        except (ValueError, KeyError, TypeError):
            log.warning("comandă invalidă pe %s: %r", m.topic, m.payload[:100]); return
        spot_id = common.spot_id_from_topic(m.topic)
        if cmd_id in seen:                      # duplicat (retry / QoS1): confirmă, dar nu redeschide
            log.info("cmd %s deja văzută, nu redeschid", cmd_id); ack(client, spot_id, cmd_id, "duplicate"); return
        if abs(common.now() - ts) > common.CMD_MAX_AGE_S:
            log.warning("cmd %s respinsă: prea veche", cmd_id); ack(client, spot_id, cmd_id, "expired"); return
        if rng.random() < args.fail:
            log.warning("actuator defect: nu răspund la %s", cmd_id); return
        seen[cmd_id] = common.now()
        time.sleep(args.delay)
        log.info("BARIERA %s DESCHISĂ (cmd %s)", spot_id, cmd_id)
        ack(client, spot_id, cmd_id, "opened")

    client = common.make_client("gate-simulator")
    client.on_connect = lambda c, *a: c.subscribe(common.SUB_CMD, qos=1)
    client.on_message = on_message
    common.connect_with_retry(client, log)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
