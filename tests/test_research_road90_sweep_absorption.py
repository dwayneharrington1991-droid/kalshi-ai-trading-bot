"""Sweep and absorption heuristics (R90-204). Research only; synthetic inputs; no predictive claim."""
import research_road90_dataset as ds


def _d(asks, bids):
    return {"imbalance_k": 0.0, "bid_wall_price": bids[0], "bid_wall_size": 1.0, "ask_wall_price": asks[0],
            "ask_wall_size": 1.0, "depth_bid_k": 1.0, "depth_ask_k": 1.0, "ask_levels": asks, "bid_levels": bids}


def test_sweep_counts_consumed_opposing_levels_for_yes_buyer():
    pts = [(0.0, 0, 0, 0, 0, _d(asks=[0.50, 0.51, 0.52], bids=[0.40])),
           (5.0, 0, 0, 0, 0, _d(asks=[0.52], bids=[0.40]))]
    times = [p[0] for p in pts]
    assert ds._sweep_at(pts, times, 1, "yes", window_s=5.0) == 2   # 0.50 and 0.51 consumed


def test_sweep_uses_yes_bids_for_no_buyer():
    pts = [(0.0, 0, 0, 0, 0, _d(asks=[0.60], bids=[0.40, 0.39])), (5.0, 0, 0, 0, 0, _d(asks=[0.60], bids=[0.39]))]
    assert ds._sweep_at(pts, [p[0] for p in pts], 1, "no", window_s=5.0) == 1


def test_sweep_missing_when_no_earlier_point_or_depth():
    pts = [(10.0, 0, 0, 0, 0, _d(asks=[0.5], bids=[0.4]))]
    assert ds._sweep_at(pts, [10.0], 0, "yes", window_s=5.0) is None
    pts = [(0.0, 0, 0, 0, 0, None), (5.0, 0, 0, 0, 0, _d(asks=[0.5], bids=[0.4]))]
    assert ds._sweep_at(pts, [0.0, 5.0], 1, "yes", window_s=5.0) is None


def test_buyer_volume_is_side_specific_and_windowed():
    vidx = ds._side_volume_index([(10.0, 4.0), (20.0, -3.0), (30.0, 6.0)])
    assert ds._buyer_volume_at(vidx, 30.0, 60.0, "yes") == 10.0   # 4 + 6
    assert ds._buyer_volume_at(vidx, 30.0, 60.0, "no") == 3.0     # the NO buyer
    assert ds._buyer_volume_at(vidx, 30.0, 15.0, "yes") == 6.0    # (15, 30]


def test_absorption_flag_needs_volume_and_persistent_wall():
    assert ds._absorption_flag(12.0, 0.0) == 1
    assert ds._absorption_flag(12.0, 0.5) == 0       # wall depleted: not absorbed
    assert ds._absorption_flag(2.0, 0.0) == 0        # too little volume
    assert ds._absorption_flag(None, 0.0) is None
    assert ds._absorption_flag(12.0, None) is None
