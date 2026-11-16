"""Populează backend-ul cu utilizatori, locuri, listări și rezervări de exemplu (demo).

Parola demo se citește din DEMO_PASSWORD (implicit doar pentru demo local, NU pentru producție).
"""
import os
import time
from datetime import datetime, timedelta, timezone

import requests

API = os.getenv("API_URL", "http://localhost:8000")


def _load_env(path: str) -> None:
    """Citește secrets/*.env local (în Docker variabilele vin din env_file)."""
    if os.path.exists(path):
        for line in open(path):
            k, _, v = line.strip().partition("=")
            if k and k not in os.environ:
                os.environ[k] = v


for _f in ("secrets/demo.env", "secrets/provisioning.env"):
    _load_env(_f)
PASSWORD = os.environ.get("DEMO_PASSWORD")
PROV_KEY = os.environ.get("PROVISIONING_KEY")
if not PASSWORD or not PROV_KEY:
    raise SystemExit("Lipsesc DEMO_PASSWORD / PROVISIONING_KEY. Rulează întâi: python tools/gen_security.py")
USERS = {"ana": "owner", "bob": "owner", "dan": "driver", "eva": "driver"}


def call(method: str, path: str, token: str | None = None, **kw):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    headers.update(kw.pop("headers", {}))
    r = requests.request(method, API + path, headers=headers, timeout=5, **kw)
    return r.status_code, r.json()


def login_all() -> dict[str, str]:
    tokens = {}
    for name, role in USERS.items():
        call("POST", "/auth/register", json={"username": name, "password": PASSWORD, "role": role},
             headers={"X-Provisioning-Key": PROV_KEY})   # 409 dacă există deja
        tokens[name] = call("POST", "/auth/login", json={"username": name, "password": PASSWORD})[1]["access_token"]
    return tokens


def main(n_spots: int = 5) -> None:
    for _ in range(30):                      # așteaptă backend-ul
        try:
            requests.get(API + "/health", timeout=2); break
        except requests.RequestException:
            time.sleep(1)
    t = login_all()
    now = datetime.now(timezone.utc)
    for i in range(1, n_spots + 1):
        sid, owner = f"A{i:03d}", ("ana" if i % 2 else "bob")
        call("POST", "/spots", t[owner], json={"id": sid})
        call("POST", "/listings", t[owner], json={"spot_id": sid, "price_per_hour": 4 + i,
             "start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=8)).isoformat()})
    print(call("POST", "/reservations", t["dan"], json={"listing_id": 1, "start": now.isoformat(),
          "end": (now + timedelta(hours=2)).isoformat()}))
    print(call("POST", "/reservations", t["eva"], json={"listing_id": 2, "start": (now + timedelta(hours=1)).isoformat(),
          "end": (now + timedelta(hours=3)).isoformat()}))
    print(f"Utilizatori demo: {', '.join(USERS)} (parola: DEMO_PASSWORD din secrets/demo.env)")


if __name__ == "__main__":
    main()
