"""Feature parity: converter (Book.top) and engine path (levels_if_valid) agree on the same messages."""
import os
from pathlib import Path

import pytest
import research_road90_book as BK
import research_road90_feature_parity as P
import research_road90_tensor as TN

REC = Path(os.path.expanduser("~")) / ".kalshi-research" / "recordings" / "ws_1797043383.jsonl.gz"


def _book():
    b = BK.Book("T")
    b.apply_snapshot({"market_ticker": "T", "yes_dollars_fp": [[0.60, 100.0]], "no_dollars_fp": [[0.39, 50.0]]}, 1.0)
    return b


def test_invalid_book_gives_no_engine_levels():
    b = _book()
    assert TN.levels_if_valid(b) is not None
    b.invalidate()
    assert b.top() is None
    assert TN.levels_if_valid(b) is None   # previously the engine path returned stale levels here


def test_valid_book_levels_equal_top_of_book():
    b = _book()
    top = b.top()
    lv = TN.levels_if_valid(b)
    assert (lv[0, 0], lv[0, 1], lv[0, 2], lv[0, 3]) == (top["bid"], top["bid_size"], top["ask"], top["ask_size"])


@pytest.mark.skipif(not REC.exists(), reason="recording not present on this machine")
def test_real_recording_replay_has_zero_mismatches():
    c = P.compare_recording(REC)
    assert c["events"] > 0 and c["compared"] > 0
    assert c["mismatch"] == 0 and c["one_none"] == 0, c["examples"]


def test_global_reconnect_is_not_a_book_comparison(monkeypatch):
    messages = [
        {"type": "connected", "received_at": 0.},
        {"type": "orderbook_snapshot", "received_at": 1.,
         "msg": {"market_ticker": "T", "yes_dollars_fp": [[.60, 100.]], "no_dollars_fp": [[.39, 50.]]}},
        {"type": "gap_invalidated", "received_at": 2.},
    ]
    monkeypatch.setattr(BK, "iter_records", lambda *args: iter(messages))
    report = P.compare_recording(Path("unused"), max_events=3)
    assert report["events"] == 3 and report["compared"] == 1 and report["both_none"] == 0
