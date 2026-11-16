import pytest
from backend import logic
from backend.db import Database
from backend.status import StatusTracker, classify_seq


@pytest.fixture
def db(tmp_path):
    d = Database(str(tmp_path / "t.db"))
    logic.create_spot(d, "A001", "ana")
    logic.create_listing(d, "A001", 1000, 10000, 10, "ana")
    return d


def test_overlap_rejected(db):
    logic.create_reservation(db, 1, "dan", 2000, 3000, now=1500)
    with pytest.raises(logic.RuleError):
        logic.create_reservation(db, 1, "eva", 2500, 3500, now=1500)
    logic.create_reservation(db, 1, "eva", 3000, 4000, now=1500)   # adiacent: OK


def test_outside_listing_rejected(db):
    with pytest.raises(logic.RuleError):
        logic.create_reservation(db, 1, "dan", 500, 3000, now=400)


def test_open_only_in_interval(db):
    r = logic.create_reservation(db, 1, "dan", 2000, 3000, now=1500)
    with pytest.raises(logic.RuleError):
        logic.authorize_open(db, r["id"], "dan", now=1999)
    logic.authorize_open(db, r["id"], "dan", now=2500)
    with pytest.raises(logic.RuleError):
        logic.authorize_open(db, r["id"], "eva", now=2500)
    logic.cancel_reservation(db, r["id"], "dan")
    with pytest.raises(logic.RuleError):
        logic.authorize_open(db, r["id"], "dan", now=2500)


def test_seq_gap():
    assert classify_seq(5, 9) == (3, 0, False)
    assert classify_seq(5, 5) == (0, 1, False)
    assert classify_seq(5, 1) == (0, 0, True)


def test_stale_is_unknown():
    t = StatusTracker()
    t.update("A", 1, 100.0, False, 100.0)
    assert t.state_of("A", at=101) == "free"
    assert t.state_of("A", at=1000) == "unknown"
