"""Autorizare pe roluri, JWT, rate limit și reguli de rezervare prin API (fără broker: DISABLE_MQTT=1)."""
import time
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

PW = "parola-de-test-1"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("DISABLE_MQTT", "1")
    monkeypatch.setenv("PROVISIONING_KEY", "cheie-provizionare-test")
    monkeypatch.setenv("JWT_SECRET", "test-secret-test-secret-test-secret-123")
    from backend import app as appmod
    sent = []
    monkeypatch.setattr(appmod, "publish_cmd", lambda spot, payload: sent.append((spot, payload)))
    appmod.open_limiter.hits.clear()
    appmod.tracker.spots.clear(); appmod.tracker.simulator_online = None
    with TestClient(appmod.app) as c:
        c.sent = sent
        c.appmod = appmod
        yield c


def user(c, name, role):
    hdr = {"X-Provisioning-Key": "cheie-provizionare-test"} if role == "owner" else {}
    assert c.post("/auth/register", json={"username": name, "password": PW, "role": role}, headers=hdr).status_code == 201
    tok = c.post("/auth/login", json={"username": name, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def iso(delta_h):
    return (datetime.now(timezone.utc) + timedelta(hours=delta_h)).isoformat()


def setup_listing(c, owner_h, spot="A001"):
    assert c.post("/spots", json={"id": spot}, headers=owner_h).status_code == 200
    r = c.post("/listings", json={"spot_id": spot, "start": iso(-1), "end": iso(5), "price_per_hour": 4}, headers=owner_h)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def make_active_reservation(c, driver_h, lid):
    # senzorul nu există => locul e "necunoscut"; simulăm un senzor online prin tracker
    c.appmod.tracker.update("A001", 1, time.time(), False, time.time())
    r = c.post("/reservations", json={"listing_id": lid, "start": iso(-0.1), "end": iso(1)}, headers=driver_h)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_requires_token(client):
    for method, path in [("get", "/spots"), ("get", "/stats"), ("post", "/reservations/1/open"), ("get", "/commands")]:
        assert getattr(client, method)(path).status_code == 401


def test_password_stored_hashed(client):
    user(client, "ana", "owner")
    row = client.appmod.db.query("SELECT pw_hash FROM users")[0]["pw_hash"]
    assert PW not in row and row.startswith("pbkdf2_sha256$")
    assert client.post("/auth/login", json={"username": "ana", "password": "gresita-123"}).status_code == 401


def test_role_separation(client):
    ana, dan = user(client, "ana", "owner"), user(client, "dan", "driver")
    lid = setup_listing(client, ana)
    assert client.post("/spots", json={"id": "B1"}, headers=dan).status_code == 403          # șoferul nu creează locuri
    assert client.post("/reservations", json={"listing_id": lid, "start": iso(0), "end": iso(1)}, headers=ana).status_code == 403


def test_owner_sees_only_own_spots_and_cannot_list_foreign(client):
    ana, bob = user(client, "ana", "owner"), user(client, "bob", "owner")
    setup_listing(client, ana, "A001"); setup_listing(client, bob, "B001")
    assert [s["id"] for s in client.get("/spots", headers=ana).json()] == ["A001"]
    assert [s["id"] for s in client.get("/spots", headers=bob).json()] == ["B001"]
    r = client.post("/listings", json={"spot_id": "A001", "start": iso(0), "end": iso(1), "price_per_hour": 1}, headers=bob)
    assert r.status_code == 403                                                              # nu listezi locul altuia
    assert client.post("/spots", json={"id": "A001"}, headers=bob).status_code == 403       # nici nu-l revendici


def test_driver_cannot_open_or_cancel_others_reservation(client):
    ana, dan, eva = user(client, "ana", "owner"), user(client, "dan", "driver"), user(client, "eva", "driver")
    rid = make_active_reservation(client, dan, setup_listing(client, ana))
    assert client.post(f"/reservations/{rid}/open", headers=eva).status_code == 403
    assert client.delete(f"/reservations/{rid}", headers=eva).status_code == 403
    assert client.sent == []                                                                 # nicio comandă emisă
    r = client.post(f"/reservations/{rid}/open", headers=dan)
    assert r.status_code == 200 and len(client.sent) == 1 and client.sent[0][0] == "A001"
    assert client.get(f"/commands/{r.json()['cmd_id']}", headers=eva).status_code == 404     # nu vede comanda altuia
    assert client.get(f"/commands/{r.json()['cmd_id']}", headers=dan).status_code == 200
    assert client.get("/commands", headers=ana).json()[0]["cmd_id"] == r.json()["cmd_id"]   # proprietarul o vede


def test_no_open_without_active_reservation(client):
    ana, dan = user(client, "ana", "owner"), user(client, "dan", "driver")
    lid = setup_listing(client, ana)
    client.appmod.tracker.update("A001", 1, time.time(), False, time.time())
    future = client.post("/reservations", json={"listing_id": lid, "start": iso(2), "end": iso(3)}, headers=dan).json()
    assert client.post(f"/reservations/{future['id']}/open", headers=dan).status_code == 403   # încă nu a început
    assert client.post("/reservations/999/open", headers=dan).status_code == 404
    assert client.sent == []


def test_overlap_and_outside_listing_via_api(client):
    ana, dan, eva = user(client, "ana", "owner"), user(client, "dan", "driver"), user(client, "eva", "driver")
    lid = setup_listing(client, ana)
    client.appmod.tracker.update("A001", 1, time.time(), False, time.time())
    ok = client.post("/reservations", json={"listing_id": lid, "start": iso(1), "end": iso(3)}, headers=dan)
    assert ok.status_code == 200
    assert client.post("/reservations", json={"listing_id": lid, "start": iso(2), "end": iso(4)}, headers=eva).status_code == 409
    assert client.post("/reservations", json={"listing_id": lid, "start": iso(4), "end": iso(9)}, headers=eva).status_code == 409
    client.delete(f"/reservations/{ok.json()['id']}", headers=dan)                          # după anulare, intervalul se eliberează
    assert client.post("/reservations", json={"listing_id": lid, "start": iso(2), "end": iso(4)}, headers=eva).status_code == 200


def test_offline_sensor_blocks_reservation(client):
    ana, dan = user(client, "ana", "owner"), user(client, "dan", "driver")
    lid = setup_listing(client, ana)                                                         # niciun mesaj de la senzor
    r = client.post("/reservations", json={"listing_id": lid, "start": iso(1), "end": iso(2)}, headers=dan)
    assert r.status_code == 409 and "necunoscut" in r.json()["detail"]


def test_open_rate_limit(client):
    ana, dan = user(client, "ana", "owner"), user(client, "dan", "driver")
    rid = make_active_reservation(client, dan, setup_listing(client, ana))
    codes = [client.post(f"/reservations/{rid}/open", headers=dan).status_code for _ in range(8)]
    assert codes[:5] == [200] * 5 and set(codes[5:]) == {429}
    assert len(client.sent) == 5                                                             # cererile blocate nu ajung la barieră


def test_bad_tokens_rejected(client):
    secret = "test-secret-test-secret-test-secret-123"
    now = int(time.time())
    expired = jwt.encode({"sub": "ana", "role": "owner", "exp": now - 10}, secret, algorithm="HS256")
    forged = jwt.encode({"sub": "ana", "role": "owner", "exp": now + 999}, "alta-cheie-alta-cheie-alta-cheie-1", algorithm="HS256")
    norole = jwt.encode({"sub": "ana", "role": "admin", "exp": now + 999}, secret, algorithm="HS256")
    for tok in (expired, forged, norole, "a.b.c", jwt.encode({"sub": "x", "role": "owner"}, None, algorithm="none")):
        assert client.get("/spots", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_invalid_spot_id_rejected(client):
    ana = user(client, "ana", "owner")
    assert client.post("/spots", json={"id": "A 1\nx"}, headers=ana).status_code == 422


def test_owner_registration_needs_provisioning_key(client):
    body = {"username": "mallory", "password": PW, "role": "owner"}
    assert client.post("/auth/register", json=body).status_code == 403
    assert client.post("/auth/register", json=body, headers={"X-Provisioning-Key": "gresita"}).status_code == 403
    assert client.post("/auth/register", json={**body, "role": "driver"}).status_code == 201     # șoferii: liber


def test_owner_registration_disabled_without_key(client, monkeypatch):
    monkeypatch.delenv("PROVISIONING_KEY")
    body = {"username": "mallory", "password": PW, "role": "owner"}
    assert client.post("/auth/register", json=body, headers={"X-Provisioning-Key": ""}).status_code == 403


@pytest.fixture
def with_model(client, tmp_path):
    """Antrenează un model mic și îl instalează în backend (în CI nu există models/occupancy.joblib)."""
    import joblib
    from ml import data as mldata
    from ml.features import FEATURES
    from ml.predictor import OccupancyPredictor
    from ml.train import fit, temporal_split
    hist = mldata.generate_history(4, 21, seed=0)
    model, codes, _, _, _ = fit(hist, temporal_split(hist))
    joblib.dump({"model": model, "spot_codes": codes, "features": FEATURES, "info": {}, "data": "test"}, tmp_path / "m.joblib")
    client.appmod.predictor = OccupancyPredictor.load(tmp_path / "m.joblib")
    return client


def test_forecast_endpoint_authorization(with_model):
    c = with_model
    ana, bob, dan = user(c, "ana", "owner"), user(c, "bob", "owner"), user(c, "dan", "driver")
    setup_listing(c, ana)
    r = c.get("/spots/A001/forecast", headers=ana)
    assert r.status_code == 200
    body = r.json()
    assert len(body["forecast"]) == 24 and all(0 <= f["p_occupied"] <= 1 for f in body["forecast"])
    assert c.get("/spots/A001/forecast", headers=bob).status_code == 404     # nu e locul lui
    assert c.get("/spots/A001/forecast", headers=dan).status_code == 403     # șoferul nu are acces
    assert c.get("/spots/A001/forecast").status_code == 401
