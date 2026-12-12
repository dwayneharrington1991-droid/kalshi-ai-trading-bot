"""Software-only fixtures for book edge cases not covered elsewhere. Synthetic data only; no predictions."""
import json

import research_road90_book as BK


def _snap(yes, no, t=1.0):
    b = BK.Book("T")
    b.apply_snapshot({"market_ticker": "T", "yes_dollars_fp": yes, "no_dollars_fp": no}, t)
    return b


def test_one_sided_book_has_no_top():
    assert _snap([[0.60, 10.0]], []).top() is None
    assert _snap([], [[0.39, 10.0]]).top() is None


def test_snapshot_replaces_previous_levels_entirely():
    b = _snap([[0.60, 10.0], [0.55, 5.0]], [[0.39, 3.0]])
    b.apply_snapshot({"market_ticker": "T", "yes_dollars_fp": [[0.58, 7.0]], "no_dollars_fp": [[0.41, 2.0]]}, 2.0)
    assert b.yes == {0.58: 7.0}
    assert b.no == {0.41: 2.0}


def test_zero_size_snapshot_entries_are_dropped():
    b = _snap([[0.60, 0.0], [0.55, 5.0]], [[0.39, 0.0]])
    assert b.yes == {0.55: 5.0} and b.no == {}


def test_prices_are_rounded_to_four_decimals_on_apply():
    b = _snap([[0.60000000001, 4.0]], [[0.39, 3.0]])
    assert list(b.yes.keys()) == [0.6]
    b.apply_delta({"market_ticker": "T", "side": "yes", "price_dollars": 0.60004, "delta_fp": 1.0}, 2.0)
    assert b.yes == {0.6: 5.0}


def test_delta_that_brings_size_to_zero_removes_the_level_and_top_follows():
    b = _snap([[0.60, 4.0], [0.55, 5.0]], [[0.39, 3.0]])
    b.apply_delta({"market_ticker": "T", "side": "yes", "price_dollars": 0.60, "delta_fp": -4.0}, 2.0)
    assert 0.60 not in b.yes
    assert b.top()["bid"] == 0.55


def test_replay_invalidates_on_reset_or_duplicate_sequence(tmp_path):
    p = tmp_path / "r.jsonl"
    rows = [
        {"type": "orderbook_snapshot", "received_at": 1.0,
         "msg": {"market_ticker": "T", "yes_dollars_fp": [[0.6, 4.0]], "no_dollars_fp": [[0.39, 3.0]]}},
        {"type": "orderbook_delta", "received_at": 2.0, "seq_status": "reset-or-duplicate",
         "msg": {"market_ticker": "T", "side": "yes", "price_dollars": 0.6, "delta_fp": 1.0}},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    books, _ = BK.replay([p])
    assert books["T"].valid is False
    assert books["T"].top() is None
