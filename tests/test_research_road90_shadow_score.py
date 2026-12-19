"""Software-correctness tests for the shadow forecast scorer (90281). Synthetic fixtures; never used as predictions."""
import gzip
import json

import research_road90_shadow_score as SS

TK = "KXBTC15M-26DEC191500-00"          # closes 15:00 ET on Dec 19 = 20:00 UTC
CLOSE = SS.market_close_epoch(TK)


def _fc(t0, horizon=60, abstain=False, median=None, ticker=TK):
    return {"engine": "price:tirex", "file": "f", "market_ticker": ticker, "decision_t": t0, "horizon_s": horizon,
            "abstain": abstain, "abstain_reason": None, "step_s": 1.0,
            "median": median if median is not None else [0.5] * 60}


def test_close_epoch_is_read_from_ticker():
    from datetime import datetime, timezone
    assert CLOSE == datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc).timestamp()   # 15:00 ET = 20:00 UTC
    assert SS.market_close_epoch("bad") is None


def test_expired_and_unreadable_are_rejected_not_scored():
    lookup = lambda tk, t: {"bid": 0.4, "ask": 0.5}
    res = SS.score([_fc(CLOSE + 1), _fc(CLOSE - 10, ticker="nope")], lookup)
    assert [r["status"] for r in res] == ["rejected", "rejected"]
    assert res[0]["reason"] == "expired_market"


def test_abstained_counted_separately():
    res = SS.score([_fc(CLOSE - 900, abstain=True)], lambda tk, t: None)
    assert res[0]["status"] == "abstained"


def test_missing_book_is_unresolved_never_guessed():
    res = SS.score([_fc(CLOSE - 900)], lambda tk, t: None)
    assert res[0]["status"] == "unresolved"


def test_scored_uses_yes_mid_at_horizon_and_persistence_baseline():
    t0 = CLOSE - 900
    med = [0.5] * 59 + [0.7]               # 60th second is index 59 for a 60 s horizon
    book = {t0: {"bid": 0.40, "ask": 0.42}, t0 + 60: {"bid": 0.60, "ask": 0.62}}
    res = SS.score([_fc(t0, median=med)], lambda tk, t: book.get(t))[0]
    assert res["status"] == "scored"
    assert abs(res["pred"] - 0.7) < 1e-12
    assert abs(res["persist"] - 0.41) < 1e-12 and abs(res["realized"] - 0.61) < 1e-12
    assert res["moved_up_pred"] is True and res["moved_up_realized"] is True


def _write(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def test_lookup_answers_with_state_as_of_query_time(tmp_path):
    snap = {"market_ticker": TK, "yes_dollars_fp": [["0.40", "10"]], "no_dollars_fp": [["0.58", "10"]]}
    later = {"market_ticker": TK, "side": "yes", "price_dollars": "0.41", "delta_fp": "10"}
    rec = tmp_path / "ws_1.jsonl.gz"
    _write(rec, [{"type": "orderbook_snapshot", "received_at": 100.0, "msg": snap},
                 {"type": "orderbook_delta", "received_at": 200.0, "msg": later},
                 {"type": "ticker", "received_at": 300.0, "msg": {}}])   # answers the 250 s query
    lookup = SS.books_lookup([rec], {TK: [150.0, 250.0]})
    before = lookup(TK, 150.0)
    after = lookup(TK, 250.0)
    assert before["bid"] == 0.40          # the delta at 200 s must not leak into a query at 150 s
    assert after["bid"] == 0.41
    assert lookup(TK, 999.0) is None      # no record at or after 999: unresolved, not guessed


def test_select_recordings_keeps_files_from_lead_before_first_decision():
    paths = ["/r/ws_1000.jsonl.gz", "/r/ws_5000.jsonl.gz.partial", "/r/ws_9000.jsonl.gz", "/r/notes.txt"]
    forecasts = [{"decision_t": 9500.0, "abstain": False}]
    got = SS.select_recordings(paths, forecasts, lead_s=1000.0)   # floor 8500
    assert got == ["/r/ws_9000.jsonl.gz"]
    assert SS.select_recordings(paths, [{"decision_t": None, "abstain": False}]) == []


def test_stream_records_matches_full_read_across_chunk_boundaries(tmp_path):
    rows = [{"type": "ticker", "received_at": float(i), "msg": {"k": "x" * 37, "i": i}} for i in range(500)]
    rec = tmp_path / "ws_9.jsonl.gz"
    _write(rec, rows)
    assert list(SS.stream_records(rec, chunk=64)) == rows
