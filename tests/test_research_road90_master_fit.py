"""MASTER weight-fitting gates (R90-188). Synthetic rows only; no predictive claim."""
import research_road90_master_fit as F


def rows(engine, n, p, label, t0=0.0):
    return [{"t": t0 + i, "label": label, "engine_id": engine, "probability": p} for i in range(n)]


def test_below_minimum_sample_is_awaiting_data():
    r = F.fit_weights(rows("A", 10, 0.6, 1), train_end_t=100.0, scored_start_t=200.0, min_n_per_engine=50)
    assert r["status"] == "awaiting_data"


def test_train_split_overlapping_scored_period_is_refused():
    r = F.fit_weights(rows("A", 60, 0.6, 1), train_end_t=300.0, scored_start_t=200.0, min_n_per_engine=50)
    assert r["status"] == "refused"


def test_rows_after_train_end_are_never_used():
    train = rows("A", 60, 0.9, 1, t0=0.0)          # t 0..59, all within train
    later = rows("A", 500, 0.1, 0, t0=1000.0)      # after train_end: must not affect the fit
    r = F.fit_weights(train + later, train_end_t=100.0, scored_start_t=200.0, min_n_per_engine=50)
    assert r["status"] == "fitted" and r["n_train"]["A"] == 60


def test_better_engine_gets_larger_weight():
    good = rows("A", 60, 0.9, 1)
    bad = rows("B", 60, 0.5, 1, t0=100.0)
    r = F.fit_weights(good + bad, train_end_t=200.0, scored_start_t=300.0, min_n_per_engine=50)
    assert r["status"] == "fitted" and r["weights"]["A"] > r["weights"]["B"]
    assert abs(sum(r["weights"].values()) - 1.0) < 1e-9
