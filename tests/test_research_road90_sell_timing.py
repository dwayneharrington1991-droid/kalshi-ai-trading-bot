"""Software tests for the SELL timing simulator. Synthetic paths only."""
import research_road90_sell_timing as s


def test_target_exit_when_bid_reaches_target_within_horizon():
    # entry 0.40 at t=0; target 0.65; bid reaches 0.66 at t=60; horizon 180
    pts = [(0.0, 0.39, 0.40), (30.0, 0.45, 0.46), (60.0, 0.66, 0.67), (200.0, 0.50, 0.51)]
    out = s.simulate(pts, 0.0, 0.40)
    assert out is not None
    # target_then_fixed sells at 0.66 (the first qualifying bid)
    assert out["target_then_fixed"] == 66 - 40 - s.L.fee_cents(0.40) - s.L.fee_cents(0.66)


def test_deterioration_exit_triggers_five_cents_below_running_best():
    pts = [(0.0, 0.39, 0.40), (30.0, 0.50, 0.51), (60.0, 0.44, 0.45), (200.0, 0.40, 0.41)]
    out = s.simulate(pts, 0.0, 0.40)
    assert out["deterioration"] == 44 - 40 - s.L.fee_cents(0.40) - s.L.fee_cents(0.44)


def test_no_exit_before_horizon_is_excluded():
    pts = [(0.0, 0.39, 0.40), (30.0, 0.41, 0.42)]  # stream ends before t+180
    assert s.simulate(pts, 0.0, 0.40) is None
