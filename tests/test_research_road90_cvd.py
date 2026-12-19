"""CVD from verified trade fields: sign convention, cumulation, causality, no order-book input. Synthetic trades."""
import inspect
import pytest
import research_road90_cvd as C


def T(ts, size, side, block=False):
    return {"ts_ms": ts, "count_fp": str(size), "taker_side": side, "is_block_trade": block}


def test_yes_takers_add_and_no_takers_subtract():
    s = C.cvd_series([T(1000, 5, "yes"), T(2000, 3, "no"), T(3000, 2, "yes")])
    assert s == [(1000, 5.0), (2000, 2.0), (3000, 4.0)]


def test_value_at_a_time_uses_only_trades_at_or_before_it():
    s = C.cvd_series([T(1000, 5, "yes"), T(2000, 3, "no")])
    assert C.cvd_at(s, 1500) == 5.0
    assert C.cvd_at(s, 2000) == 2.0
    assert C.cvd_at(s, 500) == 0.0


def test_later_trades_do_not_change_earlier_values():
    early = C.cvd_series([T(1000, 5, "yes")])
    later = C.cvd_series([T(1000, 5, "yes"), T(9000, 100, "no")])
    assert C.cvd_at(early, 1000) == C.cvd_at(later, 1000) == 5.0


def test_block_trades_can_be_excluded():
    trades = [T(1000, 5, "yes"), T(2000, 50, "yes", block=True)]
    assert C.cvd_series(trades)[-1][1] == 55.0
    assert C.cvd_series(trades, include_block=False)[-1][1] == 5.0


def test_unknown_taker_side_is_refused():
    with pytest.raises(ValueError):
        C.cvd_series([T(1000, 5, "up")])


def test_module_does_not_read_order_book_deltas():
    src = inspect.getsource(C)
    assert "orderbook" not in src and "research_road90_book" not in src and "delta_fp" not in src
