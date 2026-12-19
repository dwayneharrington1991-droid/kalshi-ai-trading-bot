"""Collective features (90221): pooled flow, CVD, agreement, dispersion, returns. Synthetic inputs only."""
import research_road90_collective as C


def test_pooled_flow_cvd_and_agreement():
    venues = {
        "a": {1: (100.0, 2.0, 0.0, 3), 2: (100.1, 1.0, 0.0, 2), 3: (100.2, 0.0, 1.0, 1)},
        "b": {1: (100.0, 0.0, 2.0, 2), 2: (100.2, 3.0, 0.0, 3), 3: (100.1, 0.0, 2.0, 2)},
    }
    rows = C.build(venues, 1, 3)
    assert rows[0]["net_flow"] == 0.0                     # 2 buy vs 2 sell pooled at t=1
    assert abs(rows[1]["cvd"] - (0.0 + (1.0 + 3.0))) < 1e-9
    assert rows[1]["dispersion_bps"] is not None and rows[1]["dispersion_bps"] > 0
    assert rows[2]["agreement"] is not None and 0.0 <= rows[2]["agreement"] <= 1.0


def test_missing_seconds_are_not_forward_filled():
    venues = {"a": {1: (100.0, 1.0, 0.0, 1)}}
    rows = C.build(venues, 1, 3)
    assert rows[1]["venues_present"] == 0 and rows[1]["net_flow"] is None


def test_no_order_book_imbalance_is_claimed():
    assert not any("imbalance" in k for k in C.build({}, 1, 1)[0])
