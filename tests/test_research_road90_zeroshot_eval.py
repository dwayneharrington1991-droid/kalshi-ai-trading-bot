"""Zero-shot evaluation helpers (90212): causal grid, sampling seed, Wilson interval, horizon limits respected."""
import research_road90_zeroshot_eval as ZE


def test_wilson_interval_brackets_the_proportion():
    lo, hi = ZE.wilson(60, 100)
    assert lo < 0.6 < hi and 0 < lo and hi < 1


def test_horizon_limits_match_the_preregistration():
    assert ZE.MODELS == {"tirex": 64, "timesfm": 128, "chronos2": 1024, "chronos_bolt": 64}
    assert max(h for h in ZE.HORIZONS if h <= ZE.MODELS["tirex"]) == 60
    assert max(h for h in ZE.HORIZONS if h <= ZE.MODELS["timesfm"]) == 120


def test_grid_is_causal_and_one_per_second():
    spy = ZE.GridSpy()
    spy.on_tick("K", 5.2, 0.40, 0.42)
    spy.on_tick("K", 5.9, 0.90, 0.92)   # same second: first value kept
    assert spy.grid["K"][5] == (0.40 + 0.42) / 2
