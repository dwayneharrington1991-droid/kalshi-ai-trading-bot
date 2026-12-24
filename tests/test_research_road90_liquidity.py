"""Liquidity model: observed-size-only fills, partial and missed outcomes. Synthetic books plus one real snapshot."""
import research_road90_book as BK
import research_road90_liquidity as LQ


def _book(yes, no):
    b = BK.Book("T")
    b.apply_snapshot({"market_ticker": "T", "yes_dollars_fp": yes, "no_dollars_fp": no}, 1.0)
    return b


def test_full_fill_at_best_ask_consumes_only_observed_size():
    b = _book([[0.60, 10.0]], [[0.39, 5.0]])     # YES ask = 1 - 0.39 = 0.61, size 5
    f = LQ.buy_yes(b, 3, limit=0.70)
    assert f.status == "FULL" and f.filled == 3 and abs(f.avg_px - 0.61) < 1e-9


def test_partial_fill_when_observed_size_runs_out():
    b = _book([[0.60, 10.0]], [[0.39, 5.0]])
    f = LQ.buy_yes(b, 8, limit=0.70)
    assert f.status == "PARTIAL" and f.filled == 5
    assert f.levels == [(0.61, 5.0)]             # never assumes more than the 5 observed


def test_missed_when_limit_is_below_best_ask():
    b = _book([[0.60, 10.0]], [[0.39, 5.0]])
    f = LQ.buy_yes(b, 1, limit=0.60)
    assert f.status == "MISSED" and f.filled == 0 and f.avg_px is None


def test_walks_multiple_ask_levels_in_price_order():
    b = _book([[0.60, 10.0]], [[0.39, 2.0], [0.38, 4.0]])   # YES asks 0.61 (2) and 0.62 (4)
    f = LQ.buy_yes(b, 5, limit=0.70)
    assert f.status == "FULL"
    assert f.levels == [(0.61, 2.0), (0.62, 3.0)]
    assert abs(f.avg_px - (2 * 0.61 + 3 * 0.62) / 5) < 1e-9


def test_exit_sells_into_observed_bids_only():
    b = _book([[0.60, 4.0], [0.58, 10.0]], [[0.39, 5.0]])
    f = LQ.sell_yes(b, 6, limit=0.58)
    assert f.status == "FULL" and f.levels == [(0.60, 4.0), (0.58, 2.0)]


def test_exit_partial_and_missed():
    b = _book([[0.60, 4.0]], [[0.39, 5.0]])
    assert LQ.sell_yes(b, 6, limit=0.55).status == "PARTIAL"
    assert LQ.sell_yes(b, 1, limit=0.65).status == "MISSED"


def test_real_snapshot_fill_uses_recorded_levels_only():
    book = _book([[0.60, 1639.59], [0.59, 300.0]], [[0.39, 7429.17]])
    f = LQ.buy_yes(book, 10000, limit=0.99)
    assert f.status == "PARTIAL"
    assert f.filled == 7429.17                    # the whole recorded ask size, not more


def test_slippage_zero_when_filled_at_top_and_positive_when_walking():
    from research_road90_liquidity import slippage
    b = _book([[0.60, 10.0]], [[0.39, 2.0], [0.38, 4.0]])   # YES asks 0.61 (2), 0.62 (4)
    s1 = slippage(b, 2, "buy", limit=0.70)
    assert s1["slippage_c"] == 0.0 and s1["top"] == 0.61
    s2 = slippage(b, 5, "buy", limit=0.70)
    assert abs(s2["slippage_c"] - ((2 * 0.61 + 3 * 0.62) / 5 - 0.61) * 100) < 1e-9
    assert "assumption" in s2 and "execution price" in s2["assumption"]


def test_sell_slippage_is_adverse_when_receiving_less_than_top():
    from research_road90_liquidity import slippage
    b = _book([[0.60, 4.0], [0.58, 10.0]], [[0.39, 5.0]])
    s = slippage(b, 6, "sell", limit=0.58)
    assert s["top"] == 0.60 and s["slippage_c"] > 0


def test_missed_fill_has_no_slippage_value():
    from research_road90_liquidity import slippage
    b = _book([[0.60, 10.0]], [[0.39, 5.0]])
    assert slippage(b, 1, "buy", limit=0.60)["slippage_c"] is None


def test_fractional_depth_remains_exact_across_levels():
    b = _book([["0.60", "1.00"]], [["0.39", "0.10"], ["0.38", "0.20"], ["0.37", "1.00"]])
    f = LQ.buy_yes(b, .30, limit=.70)
    assert f.status == "FULL" and f.filled == .30 and f.cost == .185
    assert f.levels == [(.61, .10), (.62, .20)]
