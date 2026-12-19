"""Causal wall depletion in the dataset (R90-204). Synthetic inputs only; no predictive claim."""
import research_road90_dataset as ds

def _d(bid_p, bid_s, ask_p=0.55, ask_s=10.0):
    return {"imbalance_k": 0.0, "bid_wall_price": bid_p, "bid_wall_size": bid_s,
            "ask_wall_price": ask_p, "ask_wall_size": ask_s, "depth_bid_k": 1.0, "depth_ask_k": 1.0}


def test_depletion_of_same_yes_wall_over_window():
    pts = [(0.0, 0, 0, 0, 0, _d(0.40, 100.0)), (30.0, 0, 0, 0, 0, _d(0.40, 60.0)), (60.0, 0, 0, 0, 0, _d(0.40, 25.0))]
    times = [p[0] for p in pts]
    assert ds._wall_depletion_at(pts, times, 2, "yes", window_s=60.0) == 0.75   # 100 -> 25 over 60 s
    assert ds._wall_depletion_at(pts, times, 1, "yes", window_s=60.0) is None    # no point 60 s earlier


def test_moved_wall_is_not_compared():
    pts = [(0.0, 0, 0, 0, 0, _d(0.40, 100.0)), (61.0, 0, 0, 0, 0, _d(0.38, 20.0))]
    times = [p[0] for p in pts]
    assert ds._wall_depletion_at(pts, times, 1, "yes", window_s=60.0) is None


def test_no_side_uses_ask_wall_and_missing_depth_is_none():
    pts = [(0.0, 0, 0, 0, 0, _d(0.40, 100.0, ask_p=0.55, ask_s=80.0)),
           (60.0, 0, 0, 0, 0, _d(0.40, 100.0, ask_p=0.55, ask_s=20.0))]
    times = [p[0] for p in pts]
    assert ds._wall_depletion_at(pts, times, 1, "no", window_s=60.0) == 0.75
    pts[1] = (60.0, 0, 0, 0, 0, None)
    assert ds._wall_depletion_at(pts, [p[0] for p in pts], 1, "no", window_s=60.0) is None
