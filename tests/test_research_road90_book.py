"""Software-correctness tests for the order-book reconstruction. Fixtures are synthetic and are
never used as market predictions."""
import gzip
import json

import research_road90_book as book_mod
from research_road90_book import Book, _fixture_book, replay


def test_best_yes_bid_and_derived_yes_ask_from_no_side():
    b = _fixture_book()
    assert b.best_yes_bid() == 0.41          # highest YES price with size
    assert b.best_yes_ask() == 0.44          # 1 - highest NO bid (0.56)
    top = b.top()
    assert top == {"bid": 0.41, "ask": 0.44, "spread": 0.03, "bid_size": 50.0, "ask_size": 20.0}


def test_delta_adds_and_removes_levels():
    b = _fixture_book()
    b.apply_delta({"side": "yes", "price_dollars": "0.41", "delta_fp": "-50", "clock": 2}, 1.0)
    assert b.best_yes_bid() == 0.40          # the 0.41 level emptied and was removed
    b.apply_delta({"side": "no", "price_dollars": "0.56", "delta_fp": "5", "clock": 3}, 1.1)
    assert b.best_yes_ask() == 0.44          # new best NO bid 0.56 -> YES ask 0.44


def test_deltas_are_ignored_on_an_unsynchronized_book():
    b = Book("T")
    b.apply_delta({"side": "yes", "price_dollars": "0.30", "delta_fp": "10", "clock": 1}, 0.0)
    assert not b.valid and b.best_yes_bid() is None and b.top() is None


def test_invalidate_blocks_top_until_snapshot_restores_it():
    b = _fixture_book()
    b.invalidate()
    assert b.top() is None
    b.apply_snapshot({"yes_dollars_fp": [["0.30", "10"]], "no_dollars_fp": [["0.60", "10"]], "clock": 9}, 2.0)
    assert b.top()["bid"] == 0.30 and b.top()["ask"] == 0.40


def test_replay_invalidates_after_gap_and_connection_change(tmp_path):
    recs = [
        {"received_at": 1.0, "type": "connected"},
        {"received_at": 2.0, "type": "orderbook_snapshot",
         "msg": {"market_ticker": "T", "yes_dollars_fp": [["0.40", "10"]], "no_dollars_fp": [["0.50", "10"]], "clock": 1}},
        {"received_at": 3.0, "type": "orderbook_delta", "seq_status": "ok",
         "msg": {"market_ticker": "T", "side": "yes", "price_dollars": "0.42", "delta_fp": "5", "clock": 2}},
        {"received_at": 4.0, "type": "orderbook_delta", "seq_status": "gap:2",
         "msg": {"market_ticker": "T", "side": "yes", "price_dollars": "0.43", "delta_fp": "5", "clock": 3}},
    ]
    p = tmp_path / "ws_test.jsonl.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
    books, events = replay([p])
    assert books["T"].valid is False          # gap invalidated the book
    assert books["T"].top() is None
    assert len(events) == 3                   # snapshot + two deltas were replayed in order


def test_partial_last_line_is_ignored(tmp_path):
    p = tmp_path / "partial.jsonl.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"received_at": 1.0, "type": "connected"}) + "\n")
        fh.write('{"received_at": 2.0, "type": "orderbook_sn')  # cut off mid-record
    recs = list(book_mod.iter_records(p))
    assert len(recs) == 1
