"""SELL watch state tests. Research labels only; no order fields."""
import research_road90_sell_watch as S


def test_bid_inside_band_with_depth_is_a_watch():
    r = S.sell_watch_state(0.66, 0.68, 25.0)
    assert r["state"] == "WATCH_EXIT_BAND" and r["watch"] is True


def test_bid_outside_band_is_not_a_watch():
    assert S.sell_watch_state(0.50, 0.52, 25.0)["state"] == "OUTSIDE_EXIT_BAND"
    assert S.sell_watch_state(0.80, 0.82, 25.0)["state"] == "OUTSIDE_EXIT_BAND"


def test_thin_bid_is_not_a_watch():
    assert S.sell_watch_state(0.66, 0.68, 2.0)["state"] == "THIN_BID"


def test_reversal_flag_raises_to_manual_review_state():
    assert S.sell_watch_state(0.70, 0.72, 25.0, reversal_flag=True)["state"] == "WATCH_REVERSAL_RISK"


def test_no_book_abstains():
    assert S.sell_watch_state(None, 0.5, 20.0)["state"] == "NO_BOOK"


def test_output_has_no_order_fields_and_is_manual_only():
    r = S.sell_watch_state(0.66, 0.68, 25.0)
    assert r["manual_only"] is True
    for k in ("size", "order", "qty", "limit_price", "action"):
        assert k not in r
