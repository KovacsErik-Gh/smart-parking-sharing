import numpy as np
import pandas as pd
import pytest

from ml import data as mldata
from ml.features import FEATURES, build_dataset
from ml.predictor import hourly_series, suggest_windows
from ml.train import evaluate, temporal_split


@pytest.fixture(scope="module")
def hist():
    return mldata.generate_history(n_spots=6, days=28, seed=3)


def test_generator_deterministic():
    a, b = mldata.generate_history(3, 7, seed=1), mldata.generate_history(3, 7, seed=1)
    assert a.equals(b) and not a.equals(mldata.generate_history(3, 7, seed=2))


def test_no_future_leakage_in_features(hist):
    """Schimbând valorile de după momentul t, features-urile pentru origin=t trebuie să rămână identice."""
    codes = {s: i for i, s in enumerate(sorted(hist.spot_id.unique()))}
    base = build_dataset(hist, codes)
    t = 400
    mod = hist.copy()
    pos = mod.groupby("spot_id").cumcount()
    mod.loc[pos > t, "occupied"] = 1 - mod.loc[pos > t, "occupied"]          # răstoarnă tot viitorul
    changed = build_dataset(mod, codes)
    a, b = base[base.origin == t], changed[changed.origin == t]
    pd.testing.assert_frame_equal(a[FEATURES].reset_index(drop=True), b[FEATURES].reset_index(drop=True))


def test_temporal_split_has_no_overlap(hist):
    from ml.train import fit
    split = temporal_split(hist)
    _, _, _, train, test = fit(hist, split)
    assert train["target_pos"].max() < split <= test["origin"].min()
    assert train["target_pos"].max() < test["target_pos"].min()


def test_model_not_worse_than_chance_and_beats_persistence_on_brier(hist):
    rows, _ = evaluate(hist)
    m = {r["model"]: r for r in rows if r["horizon"] == "all"}
    assert m["hist_gradient_boosting"]["accuracy"] > 0.6
    assert m["hist_gradient_boosting"]["brier"] < m["persistence"]["brier"]


def test_hourly_series_nan_before_history():
    now = 1_000_000 * 3600 + 120
    occ, times = hourly_series([(now - 5 * 3600, 1), (now - 2 * 3600, 0)], now, n=10)
    assert np.isnan(occ[:4]).all() and occ[5] == 1 and occ[9] == 0 and len(times) == 10


def test_suggest_windows():
    t = list(pd.date_range("2026-01-01", periods=8, freq="h", tz="UTC").to_pydatetime())
    w = suggest_windows(t, [.9, .1, .1, .2, .9, .1, .9, .1], threshold=0.3, min_len=2)
    assert len(w) == 1 and w[0]["hours"] == 3
