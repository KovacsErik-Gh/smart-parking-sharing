"""Senzori virtuali de parcare: date sintetice sau replay CSV (ts,spot_id,occupied)."""
from __future__ import annotations

import argparse
import csv
import math
import random
import signal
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
    ap.add_argument("--no-sim-state", action="store_true", help="fără last will / topic de stare (izolează planul de date, pentru experimente)")
    ap.add_argument("--max-inflight", type=int, default=20, help="mesaje QoS1 în zbor (1 = senzor simplu, retransmitere ordonată)")
    ap.add_argument("--drain-timeout", type=float, default=15.0, help="la oprire: așteaptă PUBACK-urile QoS1 (s)")
    args = ap.parse_args()

    log = common.setup_logging("spot_sim")
    rng = random.Random(args.seed)
    client = common.make_client("spot-simulator", None if args.no_sim_state else common.TOPIC_SIM_STATE, "offline")
    client.max_inflight_messages_set(args.max_inflight)
    client.max_queued_messages_set(0)      # coadă nelimitată (nu pierde mesaje când e deconectat)
    if not args.no_sim_state:
        client.on_connect = lambda c, *a: c.publish(common.TOPIC_SIM_STATE, "online", qos=1, retain=True)
    common.connect_with_retry(client, log)
    client.loop_start()

    ids = [f"{args.prefix}{i:03d}" for i in range(1, args.spots + 1)]
    seqs = {i: 0 for i in ids}
    states = {i: SyntheticSpot(i, rng) for i in ids}
    replay = load_csv(args.csv) if args.csv else None
    if replay:
        ids = sorted({r[1] for r in replay}); seqs = {i: 0 for i in ids}

    acked: set[int] = set()   # mid-uri confirmate (PUBACK); is_published() aruncă excepție când e deconectat
    sent_mids: list[int] = []
    client.on_publish = lambda c, u, mid, *a: acked.add(mid)

    def publish(spot_id: str, occupied: bool) -> None:
        seqs[spot_id] += 1                       # seq crește și când mesajul se "pierde"
        if rng.random() < args.loss:
            return
        msg = {"spot_id": spot_id, "seq": seqs[spot_id], "ts": common.now(), "occupied": occupied}
        info = client.publish(common.TOPIC_STATUS.format(id=spot_id), common.dumps(msg), qos=args.qos, retain=True)
        if args.qos > 0:
            sent_mids.append(info.mid)

    def _term(*_):
        raise KeyboardInterrupt      # SIGTERM (docker stop) = oprire curată, ca Ctrl+C
    signal.signal(signal.SIGTERM, _term)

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
        # așteaptă confirmările (PUBACK) pentru mesajele QoS1 în zbor, altfel s-ar pierde la oprire
        deadline = time.time() + args.drain_timeout
        while sent_mids and time.time() < deadline and not set(sent_mids[-5000:]) <= acked:
            time.sleep(0.05)
        if sent_mids and not set(sent_mids[-5000:]) <= acked:
            log.warning("la oprire: %d mesaje QoS1 neconfirmate", len(set(sent_mids[-5000:]) - acked))
        # oprire curată: last will NU se declanșează, deci publicăm "offline" explicit
        if not args.no_sim_state:
            client.publish(common.TOPIC_SIM_STATE, "offline", qos=1, retain=True).wait_for_publish(2)
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
