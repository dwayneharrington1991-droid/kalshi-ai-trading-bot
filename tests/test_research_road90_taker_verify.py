import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "research_road90_taker_verify.py"
spec = importlib.util.spec_from_file_location("tv", SCRIPT)
tv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tv)


def _snap():
    return {"type": "orderbook_snapshot", "msg": {
        "market_ticker": "M", "yes_dollars_fp": [["0.4000", "10.00"]],
        "no_dollars_fp": [["0.5000", "10.00"]]}}  # YES bid 0.40, YES ask 0.50


def _trade(price, taker):
    return {"type": "trade", "msg": {"market_ticker": "M", "yes_price_dollars": price,
                                     "taker_side": taker, "taker_book_side": "bid"}}


def test_yes_taker_at_ask_and_no_taker_at_yes_bid():
    by_side, _, skipped = tv.classify([_snap(), _trade("0.5000", "yes"), _trade("0.4000", "no")])
    assert by_side[("yes", "at_yes_ask")] == 1
    assert by_side[("no", "at_yes_bid")] == 1
    assert skipped == 0


def test_residual_float_level_does_not_create_crossed_book():
    recs = [_snap(), {"type": "orderbook_delta", "msg": {"market_ticker": "M", "side": "yes",
                                                        "price_dollars": "0.4100", "delta_fp": "0.10"}},
            {"type": "orderbook_delta", "msg": {"market_ticker": "M", "side": "yes",
                                                "price_dollars": "0.4100", "delta_fp": "-0.10"}},
            _trade("0.5000", "yes")]
    by_side, _, _ = tv.classify(recs)
    assert by_side[("yes", "at_yes_ask")] == 1  # level at 0.41 fully removed, ask still 0.50


def test_trade_without_book_is_skipped():
    _, _, skipped = tv.classify([_trade("0.5000", "yes")])
    assert skipped == 1
