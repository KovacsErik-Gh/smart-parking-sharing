"""Senzori virtuali de parcare: date sintetice sau replay CSV (ts,spot_id,occupied)."""
from __future__ import annotations

import argparse
import csv
import math
import random
import time
from datetime import datetime, timezone

import common


def occupancy_prob(hour: float) -> float:
    """Probabilitatea de ocupare în funcție de ora zilei (vârf ziua)."""
    return 0.15 + 0.7 * math.exp(-((hour - 13) ** 2) / 18)


class SyntheticSpot:
    def __init__(self, spot_id: str, rng: random.Random):
        self.spot_id, self.rng, self.occupied = spot_id, rng, False

    def step(self, hour: float) -> bool:
        target = self.rng.random() < occupancy_prob(hour)
        if self.rng.random() < 0.1:       # schimbă starea doar uneori (inerție)
            self.occupied = target
        return self.occupied


def load_csv(path: str) -> list[tuple[float, str, bool]]:
    with open(path, newline="") as f:
        rows = [(float(r["ts"]), r["spot_id"], r["occupied"] in ("1", "true", "True"))
                for r in csv.DictReader(f)]
    return sorted(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spots", type=int, default=5)
    ap.add_argument("--period", type=float, default=common.STATUS_PERIOD_S, help="secunde între mesaje")
    ap.add_argument("--loss", type=float, default=0.0, help="probabilitatea de pierdere a unui mesaj (0..1)")
    ap.add_argument("--qos", type=int, default=1, choices=[0, 1])
    ap.add_argument("--csv", help="replay dintr-un CSV (ts,spot_id,occupied)")
    ap.add_argument("--speed", type=float, default=1.0, help="accelerare replay / timp simulat")
    ap.add_argument("--count", type=int, default=0, help="oprește după N runde (0 = infinit)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--prefix", default="A")
    args = ap.parse_args()

    log = common.setup_logging("spot_sim")
    rng = random.Random(args.seed)
    client = common.make_client("spot-simulator", common.TOPIC_SIM_STATE, "offline")
    client.on_connect = lambda c, *a: c.publish(common.TOPIC_SIM_STATE, "online", qos=1, retain=True)
    common.connect_with_retry(client, log)
    client.loop_start()

    ids = [f"{args.prefix}{i:03d}" for i in range(1, args.spots + 1)]
    seqs = {i: 0 for i in ids}
    states = {i: SyntheticSpot(i, rng) for i in ids}
    replay = load_csv(args.csv) if args.csv else None
    if replay:
        ids = sorted({r[1] for r in replay}); seqs = {i: 0 for i in ids}

    def publish(spot_id: str, occupied: bool) -> None:
        seqs[spot_id] += 1                       # seq crește și când mesajul se "pierde"
        if rng.random() < args.loss:
            return
        msg = {"spot_id": spot_id, "seq": seqs[spot_id], "ts": common.now(), "occupied": occupied}
        client.publish(common.TOPIC_STATUS.format(id=spot_id), common.dumps(msg), qos=args.qos, retain=True)

    try:
        if replay:
            t0, wall0 = replay[0][0], time.time()
            for ts, spot_id, occ in replay:
                delay = (ts - t0) / args.speed - (time.time() - wall0)
                if delay > 0:
                    time.sleep(delay)
                publish(spot_id, occ)
            log.info("replay terminat")
        else:
            sim_start = time.time(); rounds = 0
            while args.count == 0 or rounds < args.count:
                hour = datetime.fromtimestamp(sim_start + (time.time() - sim_start) * args.speed,
                                              timezone.utc).hour
                for i in ids:
                    publish(i, states[i].step(hour))
                rounds += 1
                time.sleep(args.period)
    except KeyboardInterrupt:
        pass
    finally:
        # oprire curată: last will NU se declanșează, deci publicăm "offline" explicit
        client.publish(common.TOPIC_SIM_STATE, "offline", qos=1, retain=True).wait_for_publish(2)
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
