"""Bariera simulată: primește `cmd`, trimite `ack`. Idempotentă și respinge comenzi vechi/duplicate."""
from __future__ import annotations

import argparse
import json
import random
import time

import common


class GateLogic:
    """Decizia barierei, separată de MQTT (testabilă). Returnează (acțiune, status_ack|None)."""
    def __init__(self, fail: float = 0.0, rng: random.Random | None = None, max_age: float | None = None):
        self.fail, self.rng = fail, rng or random.Random()
        self.max_age = common.CMD_MAX_AGE_S if max_age is None else max_age
        self.seen: set[str] = set()        # cmd_id deja executate

    def handle(self, cmd_id: str, ts: float, now: float) -> tuple[str, str | None]:
        if cmd_id in self.seen:            # retry / duplicat QoS1 / replay: NU redeschide
            return "ignore", "duplicate"
        if abs(now - ts) > self.max_age:   # replay al unei comenzi vechi
            return "ignore", "expired"
        if self.rng.random() < self.fail:  # actuator defect: nu răspunde deloc
            return "ignore", None
        self.seen.add(cmd_id)
        return "open", "opened"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fail", type=float, default=0.0, help="probabilitatea ca actuatorul să nu răspundă")
    ap.add_argument("--delay", type=float, default=0.2, help="durata simulată a deschiderii (s)")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    log = common.setup_logging("gate_sim")
    gate = GateLogic(args.fail, random.Random(args.seed))

    def on_message(client, _ud, m):
        try:
            cmd = json.loads(m.payload)
            cmd_id, ts = str(cmd["cmd_id"]), float(cmd["ts"])
            if cmd.get("action") != "open":
                raise ValueError("action necunoscută")
            spot_id = common.spot_id_from_topic(m.topic)
        except (ValueError, KeyError, TypeError):
            log.warning("comandă invalidă pe %s: %r", m.topic, m.payload[:100]); return
        action, status = gate.handle(cmd_id, ts, common.now())
        if action == "open":
            time.sleep(args.delay)
            log.info("BARIERA %s DESCHISĂ (cmd %s)", spot_id, cmd_id)
        elif status is None:
            log.warning("actuator defect: nu răspund la %s", cmd_id)
        else:
            log.warning("cmd %s ignorată: %s", cmd_id, status)
        if status:
            msg = {"spot_id": spot_id, "cmd_id": cmd_id, "ts": common.now(), "status": status}
            client.publish(common.TOPIC_ACK.format(id=spot_id), common.dumps(msg), qos=1)

    client = common.make_client("gate-simulator")
    client.on_connect = lambda c, *a: c.subscribe(common.SUB_CMD, qos=1)
    client.on_message = on_message
    common.connect_with_retry(client, log)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
