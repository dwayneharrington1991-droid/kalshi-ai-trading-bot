"""Dataset wiring of depth features (R90-204): side perspective and missing handling. Synthetic only."""
import research_road90_dataset as ds

D = {"imbalance_k": 0.2, "bid_wall_size": 300.0, "ask_wall_size": 50.0, "depth_bid_k": 400.0, "depth_ask_k": 250.0}


def test_yes_side_uses_yes_view():
    out = ds._side_depth(D, "yes")
    assert out == {"depth_imbalance_k": 0.2, "depth_same_wall_size": 300.0, "depth_opp_wall_size": 50.0,
                   "depth_same_k": 400.0, "depth_opp_k": 250.0}


def test_no_side_is_flipped_not_copied():
    out = ds._side_depth(D, "no")
    assert out["depth_imbalance_k"] == -0.2
    assert out["depth_same_wall_size"] == 50.0 and out["depth_opp_wall_size"] == 300.0
    assert out["depth_same_k"] == 250.0 and out["depth_opp_k"] == 400.0


def test_missing_depth_is_none_not_zero():
    out = ds._side_depth(None, "yes")
    assert all(v is None for v in out.values())
