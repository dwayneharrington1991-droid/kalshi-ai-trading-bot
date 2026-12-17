import numpy as np
import pytest

from research_road94_price_path import DURATION, block_radius, features, proxy_first_passage, quote_grid


def test_market_calibration_keeps_whole_blocks_and_abstains_on_tiny_samples():
    assert block_radius([.1, .7, .2, .3, .4], [1, 1, 2, 3, 4], alpha=.4) == .4
    assert block_radius([.2, .3], [1, 2]) is None
    with pytest.raises(ValueError, match="calibration"):
        block_radius([float("nan")], [1])


def test_trade_feature_uses_receipt_time_and_ignores_end_of_market_trade():
    grid = np.tile([.4, .42], (DURATION, 1))
    by_second = dict(features(grid, [(30.1, 3), (899.9, 2)]))
    assert by_second[30][-6:] == (0., 0., 0., 0., 0., 0.)
    assert by_second[45][-3:] == pytest.approx((1., np.log(4), np.log(2)))


def test_quote_proxy_does_not_fill_gaps_with_terminal_quotes():
    grid = quote_grid([(2.5, .40, .42), (2.5, .41, .43), (4., .45, .47)])
    assert np.isnan(grid[3]).all()
    assert grid[4, 0] == .45
    assert np.isnan(grid[10]).all()


def test_path_does_not_credit_transient_target_or_cross_missing_observation():
    grid = np.tile([.39, .41], (40, 1))
    grid[10:12, 0] = .70
    assert proxy_first_passage(grid, .70, 5) == ("target_decayed", None)
    grid[15, 0] = .70
    assert proxy_first_passage(grid, .70, 5) == ("target_retained", 15)
    grid[14, 0] = np.nan
    assert proxy_first_passage(grid, .70, 5) == ("exit_unobserved", None)
