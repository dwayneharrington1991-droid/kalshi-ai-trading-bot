"""Ask-series builder tests (R90-190): synthetic recordings, a gap clears the state, asks are the executable YES ask."""
import gzip
import json
import research_road90_ask_series as AS


def write_rec(path, records):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def test_ask_is_one_minus_best_no_bid_and_gap_clears_state(tmp_path):
    p = tmp_path / "ws_synth.jsonl.gz"
    snap = {"market_ticker": "KX-1", "yes_dollars_fp": [["0.40", "10"]], "no_dollars_fp": [["0.50", "10"]]}
    write_rec(p, [
        {"type": "orderbook_snapshot", "received_at": 1.0, "msg": snap},
        {"type": "gap_invalidated", "received_at": 2.0, "msg": {}},
        {"type": "orderbook_snapshot", "received_at": 3.0, "msg": snap},
    ])
    s = AS.ask_series_from_recordings([p])
    assert s["KX-1"][0] == (1.0, 0.5)            # ask = 1 - best NO bid = 1 - 0.50
    assert all(t != 2.0 for t, _ in s["KX-1"])   # nothing is emitted from the invalidated period
    assert s["KX-1"][-1] == (3.0, 0.5)


def test_side_ask_series_uses_no_ask_for_no_side():
    top = [(1.0, 0.40, 0.42), (2.0, 0.44, 0.46)]
    assert AS.side_ask_series(top, "yes") == [(1.0, 0.42), (2.0, 0.46)]
    assert AS.side_ask_series(top, "no") == [(1.0, 0.6), (2.0, 0.56)]   # NO ask = 1 - YES bid
