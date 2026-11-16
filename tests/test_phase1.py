import random

import pytest
from pydantic import ValidationError

from backend import logic
from backend.db import Database
from backend.schemas import AckMsg, StatusMsg
from simulator.gate_simulator import GateLogic


@pytest.fixture
def db(tmp_path):
    d = Database(str(tmp_path / "t.db"))
    logic.create_spot(d, "A001", "ana")
    logic.create_listing(d, "A001", 0, 10**6, 10, "ana")
    logic.create_reservation(d, 1, "dan", 100, 5000, now=50)
    return d


def test_status_payload_validation():
    StatusMsg.model_validate_json('{"spot_id":"A1","seq":1,"ts":1.5,"occupied":true}')
    for bad in ['{"spot_id":"A1","seq":0,"ts":1,"occupied":true}',     # seq invalid
                '{"spot_id":"A1","seq":1,"ts":1,"occupied":"yes"}',    # tip greșit (strict)
                '{"spot_id":"A1"}', 'nu e json', '[]']:
        with pytest.raises(ValidationError):
            StatusMsg.model_validate_json(bad)
    with pytest.raises(ValidationError):
        AckMsg.model_validate_json('{"spot_id":"A1","cmd_id":"","ts":1,"status":"x"}')


def test_retry_once_then_failed(db):
    sent = []
    cmd = logic.new_command(db, 1, "A001", now=1000)
    pub = lambda spot, payload: sent.append(payload)
    assert logic.process_timeouts(db, pub, now=1001, timeout=3) == {"retried": 0, "failed": 0}
    assert logic.process_timeouts(db, pub, now=1004, timeout=3) == {"retried": 1, "failed": 0}
    assert sent[0]["cmd_id"] == cmd["cmd_id"]                 # același cmd_id => idempotent
    assert logic.process_timeouts(db, pub, now=1008, timeout=3) == {"retried": 0, "failed": 1}
    row = db.query("SELECT * FROM commands")[0]
    assert (row["status"], row["attempts"]) == ("failed", 2) and len(sent) == 1


def test_ack_stops_retry_and_is_idempotent(db):
    cmd = logic.new_command(db, 1, "A001", now=1000)
    assert logic.record_ack(db, cmd["cmd_id"], 1000.2, "opened", 1000.25)
    assert not logic.record_ack(db, cmd["cmd_id"], 1000.9, "duplicate", 1001)   # al doilea ack ignorat
    assert logic.process_timeouts(db, lambda *a: 1 / 0, now=2000, timeout=3) == {"retried": 0, "failed": 0}
    assert db.query("SELECT latency_ms FROM commands")[0]["latency_ms"] == pytest.approx(250)


def test_gate_idempotent_and_replay():
    g = GateLogic(max_age=10)
    assert g.handle("c1", 100, now=101) == ("open", "opened")
    assert g.handle("c1", 100, now=102) == ("ignore", "duplicate")     # nu redeschide
    assert g.handle("c2", 100, now=200) == ("ignore", "expired")       # comandă veche (replay)
    assert GateLogic(fail=1.0, rng=random.Random(1)).handle("c3", 100, now=100) == ("ignore", None)


def test_unknown_spot_not_reservable(tmp_path):
    d = Database(str(tmp_path / "t.db"))
    logic.create_spot(d, "A001", "ana"); logic.create_listing(d, "A001", 0, 10**6, 10, "ana")
    with pytest.raises(logic.RuleError) as e:
        logic.create_reservation(d, 1, "dan", 100, 200, now=50, spot_state=lambda s: "unknown")
    assert e.value.code == 409
    logic.create_reservation(d, 1, "dan", 100, 200, now=50, spot_state=lambda s: "free")
