"""Tests for executed-trade parsing, dedupe and causal CVD. Synthetic messages; field names as observed."""
import pytest
import research_road90_trades as T


def _msg(tid="t1", taker="yes", yes="0.42", no="0.58", count="10.00", block=False, ts=1000, ts_ms=1000500):
    return {"trade_id": tid, "market_ticker": "KXBTC15M-TEST", "yes_price_dollars": yes, "no_price_dollars": no,
            "count_fp": count, "taker_side": taker, "taker_outcome_side": "yes", "taker_book_side": "bid",
            "is_block_trade": block, "ts": ts, "ts_ms": ts_ms}


def test_valid_trade_parses_with_all_fields_and_raw_kept():
    t = T.parse_trade(_msg(), 5.0)
    assert t["yes_price"] == 0.42 and t["count"] == 10.0 and t["taker_side"] == "yes"
    assert t["raw"]["taker_book_side"] == "bid"


@pytest.mark.parametrize("field", ["trade_id", "count_fp", "taker_side", "is_block_trade"])
def test_missing_field_is_refused(field):
    m = _msg()
    del m[field]
    with pytest.raises(T.TradeRefused):
        T.parse_trade(m, 1.0)


@pytest.mark.parametrize("bad", [{"yes": "1.2"}, {"yes": "0"}, {"count": "0"}, {"count": "nan"}, {"taker": "up"}, {"yes": "x"}])
def test_invalid_values_are_refused(bad):
    kw = {}
    if "yes" in bad: kw["yes"] = bad["yes"]
    if "count" in bad: kw["count"] = bad["count"]
    if "taker" in bad: kw["taker"] = bad["taker"]
    with pytest.raises(T.TradeRefused):
        T.parse_trade(_msg(**kw), 1.0)


def test_duplicate_trade_id_is_counted_once():
    s = T.TradeStore()
    assert s.add(_msg("a"), 1.0) is True
    assert s.add(_msg("a"), 2.0) is False
    assert len(s.trades) == 1 and s.duplicates == 1


def test_cvd_is_causal_later_trades_do_not_change_earlier_points():
    base = [T.parse_trade(_msg("a", "yes", count="5"), 1.0), T.parse_trade(_msg("b", "no", count="3"), 2.0)]
    early = T.cvd_series(base)
    later = T.cvd_series(base + [T.parse_trade(_msg("c", "yes", count="100"), 3.0)])
    assert early[0]["cvd"] == later[0]["cvd"] and early[1]["cvd"] == later[1]["cvd"]


def test_cvd_marks_mapping_unverified():
    s = T.cvd_series([T.parse_trade(_msg("a"), 1.0)])
    assert s[0]["mapping"] == "UNVERIFIED"
    assert s[0]["cvd"] == 10.0
