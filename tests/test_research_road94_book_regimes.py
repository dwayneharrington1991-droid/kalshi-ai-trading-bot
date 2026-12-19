import numpy as np
import pytest

from research_road94_book_regimes import cusum, grid, price_band, replay


def test_receive_clock_never_forwards_future_quote_or_stale_depth():
    quote = (1.1, 1, .29, .30, 10., 10., 30., 30.)
    observed = grid([quote])
    assert np.isnan(observed[1, 0])
    assert observed[2, 0] == .29
    assert np.isnan(observed[7, 0])


def test_cusum_resets_on_reversal_and_keeps_rise_fall_distinct():
    assert cusum([.02, .02, -.025], .005) == pytest.approx((0, .02))
    assert price_band(.001) == "at_most_0.1%"
    assert price_band(.02) == "1–5%"


def test_delayed_execution_needs_new_quote_and_surviving_target():
    decision = 61
    rows = np.tile([.29, .30, 3., 3., 9., 9., 0.], (31, 1))
    rows[:, 6] = np.arange(len(rows)) + decision - .3
    rows[10:, 0] = .70
    assert replay(rows, decision, .65, 3) == ("target", pytest.approx(.40))
    rows[12, 0] = .15
    assert replay(rows, decision, .65, 3)[0] == "barrier_no_target"
    rows[12, 0] = np.nan
    assert replay(rows, decision, .65, 3)[0] == "unresolved"
    rows[:10, 6] = decision - .3
    assert replay(rows, decision, .65, 3)[0] == "unresolved"
