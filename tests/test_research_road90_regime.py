"""Tests for Engine F regime features. Synthetic series with known answers."""
import math
import research_road90_regime as R


def test_range_position_is_zero_at_low_and_one_at_high():
    times = [0, 1, 2, 3, 4]
    assert R.range_position(times, [100, 101, 102, 103, 104], 4, 10) == 1.0
    assert R.range_position(times, [104, 103, 102, 101, 100], 4, 10) == 0.0


def test_flat_range_has_no_position():
    assert R.range_position([0, 1, 2], [100, 100, 100], 2, 10) is None


def test_momentum_is_the_log_return_over_the_window():
    times = list(range(0, 61))
    prices = [100.0 * math.exp(0.01 * i / 60) for i in range(61)]
    assert abs(R.momentum(times, prices, 60, 60) - 0.01) < 1e-9


def test_short_history_gives_no_momentum():
    assert R.momentum([50, 51], [100, 101], 51, 60) is None


def test_realized_vol_is_zero_for_a_constant_series_with_no_returns():
    times = list(range(0, 30))
    prices = [100.0] * 30
    v = R.realized_vol(times, prices, 29, 30)
    assert v == 0.0


def test_momentum_x_vol_is_the_product_of_the_two_features():
    times = list(range(0, 61))
    prices = [100.0 * math.exp(0.01 * i / 60) * (1.0 + (0.001 if i % 2 else -0.001)) for i in range(61)]
    m = R.momentum(times, prices, 60, 60)
    v = R.realized_vol(times, prices, 60, 60)
    assert abs(R.momentum_x_vol(times, prices, 60, 60) - m * v) < 1e-12


def test_low_price_alone_does_not_change_the_features():
    times = list(range(0, 61))
    high = [100.0 + 0.01 * i for i in range(61)]
    low = [x / 1000.0 for x in high]          # same relative path at a tiny level
    assert abs(R.momentum(times, high, 60, 60) - R.momentum(times, low, 60, 60)) < 1e-12
    assert abs(R.range_position(times, high, 60, 60) - R.range_position(times, low, 60, 60)) < 1e-12
