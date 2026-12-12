"""Replay driver (R90-235): recorded books reach the worker's fast path; gaps invalidate; no model is required."""
import gzip
import json
import research_road90_feed_driver as FD
import research_road90_lowlatency as LL


def test_replay_feeds_both_sides_and_gap_clears_state(tmp_path):
    p = tmp_path / "ws_synth.jsonl.gz"
    snap = {"market_ticker": "KX-1", "yes_dollars_fp": [["0.40", "10"]], "no_dollars_fp": [["0.50", "10"]]}
    delta = {"market_ticker": "KX-1", "side": "yes", "price_dollars": "0.44", "delta_fp": "5"}
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        for r in [{"type": "orderbook_snapshot", "received_at": 1.0, "msg": snap},
                  {"type": "orderbook_delta", "received_at": 2.0, "msg": delta},
                  {"type": "gap_invalidated", "received_at": 3.0, "msg": {}},
                  {"type": "orderbook_snapshot", "received_at": 4.0, "msg": snap}]:
            fh.write(json.dumps(r) + "\n")
    w = LL.Worker({})
    n = FD.drive(p, w)
    fast = [r for r in w.records if r["kind"] == "fast"]
    assert n == len(fast) >= 2
    assert all("no_ask" in r and "up_move_5s" in r and "down_move_5s" in r for r in fast)
    assert fast[0]["no_ask"] == 0.6                       # NO ask = 1 - YES bid (0.40)


def test_live_tail_reads_only_new_data_from_a_growing_gzip(tmp_path):
    import zlib
    p = tmp_path / "ws_live.jsonl.gz.partial"
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    snap = {"market_ticker": "KX-2", "yes_dollars_fp": [["0.30", "5"]], "no_dollars_fp": [["0.60", "5"]]}
    first = comp.compress((json.dumps({"type": "orderbook_snapshot", "received_at": 1.0, "msg": snap}) + "\n").encode())
    first += comp.flush(zlib.Z_SYNC_FLUSH)
    p.write_bytes(first)
    tail = FD.GzipTail(p)
    got1 = tail.poll()
    assert [r["received_at"] for r in got1] == [1.0]
    more = comp.compress((json.dumps({"type": "orderbook_snapshot", "received_at": 2.0, "msg": snap}) + "\n").encode())
    more += comp.flush(zlib.Z_SYNC_FLUSH)
    p.write_bytes(first + more)
    got2 = tail.poll()
    assert [r["received_at"] for r in got2] == [2.0]         # the first record is not re-delivered
    assert tail.poll() == []
