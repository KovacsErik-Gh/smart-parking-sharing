"""Populează backend-ul cu locuri, listări și rezervări de exemplu (folosit de demo și de compose)."""
import os
import time
from datetime import datetime, timedelta, timezone

import requests

API = os.getenv("API_URL", "http://localhost:8000")


def call(method: str, path: str, **kw):
    r = requests.request(method, API + path, timeout=5, **kw)
    return r.status_code, r.json()


def main(n_spots: int = 5) -> None:
    for _ in range(30):                      # așteaptă backend-ul
        try:
            requests.get(API + "/health", timeout=2); break
        except requests.RequestException:
            time.sleep(1)
    now = datetime.now(timezone.utc)
    for i in range(1, n_spots + 1):
        sid = f"A{i:03d}"
        call("POST", "/spots", json={"id": sid, "owner": "ana" if i % 2 else "bob"})
        call("POST", "/listings", json={"spot_id": sid, "price_per_hour": 4 + i,
             "start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=8)).isoformat()})
    print(call("POST", "/reservations", json={"listing_id": 1, "driver": "dan",
          "start": now.isoformat(), "end": (now + timedelta(hours=2)).isoformat()}))
    print(call("POST", "/reservations", json={"listing_id": 2, "driver": "eva",
          "start": (now + timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=3)).isoformat()}))


if __name__ == "__main__":
    main()
