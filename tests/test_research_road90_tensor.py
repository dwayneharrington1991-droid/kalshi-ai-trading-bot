"""Software tests for the Kalshi depth tensor. Synthetic books only."""
import math
import numpy as np
import research_road90_tensor as tz


def test_levels_map_yes_bids_and_no_derived_asks():
    yes = {0.40: 100.0, 0.39: 50.0}
    no = {0.55: 80.0, 0.54: 20.0}  # asks: 0.45 (size 80), 0.46 (size 20)
    lv, counts = tz.levels_from_book(yes, no)
    assert counts == (2, 2)
    assert lv[0, 0] == 0.40 and lv[0, 1] == 100.0
    assert lv[1, 0] == 0.39 and lv[1, 1] == 50.0
    assert round(lv[0, 2], 4) == 0.45 and lv[0, 3] == 80.0  # best (lowest) ask
    assert round(lv[1, 2], 4) == 0.46 and lv[1, 3] == 20.0


def test_missing_levels_are_zero_padded_and_counted():
    lv, counts = tz.levels_from_book({0.40: 10.0}, {})
    assert counts == (1, 0)
    assert np.all(lv[1:, :] == 0)
    assert tz.mid_of(lv) is None  # one-sided book has no mid


def test_window_shape_and_channel_layout():
    lv, _ = tz.levels_from_book({0.40: 100.0}, {0.55: 100.0})
    states = [(1000.0 + k * 0.5, lv) for k in range(400)]
    x, audit = tz.window_at(states, T=1100.0, W=100)
    assert x.shape == (100, tz.N_LEVELS, tz.CHANNELS)
    assert math.isclose(x[0, 0, 0], 0.40, rel_tol=1e-6)
    assert math.isclose(x[0, 0, 1], math.log1p(100.0), rel_tol=1e-6)
    assert math.isclose(x[0, 0, 2], 0.45, rel_tol=1e-6)
    # constant mid -> zero return channel
    assert np.allclose(x[:, :, 4], 0.0)


def test_stale_state_invalidates_the_window():
    lv, _ = tz.levels_from_book({0.40: 1.0}, {0.55: 1.0})
    states = [(1000.0, lv)]  # nothing after 1000
    x, audit = tz.window_at(states, T=1100.0, W=10)
    assert x is None and audit["reason"] == "no_fresh_state"


def test_mid_return_channel_reflects_price_move():
    lv_a, _ = tz.levels_from_book({0.40: 1.0}, {0.60: 1.0})  # mid 0.50
    lv_b, _ = tz.levels_from_book({0.44: 1.0}, {0.60: 1.0})  # mid 0.52
    states = [(40.0 + k, lv_a) for k in range(10)] + [(50.0 + k, lv_b) for k in range(11)]
    x, _ = tz.window_at(states, T=60.0, W=20)
    assert x is not None
    # window covers seconds 41..60; the mid jumps at second 50 (row 9), then stays flat
    assert x[9, 0, 4] > 0
    assert x[-1, 0, 4] == 0
