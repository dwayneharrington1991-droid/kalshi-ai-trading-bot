"""Software-correctness tests for the live FLIP V0 monitor (90285). Synthetic records only; never predictions."""
import gzip
import json

import research_road90_flip_monitor as FM
import research_road90_flip_research as FR
import research_road90_ledger as LG

import pytest


@pytest.fixture(autouse=True)
def _isolated_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(FM, "HEARTBEAT", tmp_path / "heartbeat.jsonl")


TK = "KXBTC15M-26DEC191500-00"            # closes 20:00 UTC
CLOSE = FM.SS.market_close_epoch(TK)


def _snap(t, yes_bid, no_bid):
    # YES ask = 1 - best NO bid; NO ask = 1 - best YES bid. Use yes bid = yes_bid, no bid = no_bid.
    return {"type": "orderbook_snapshot", "received_at": t,
            "msg": {"market_ticker": TK, "yes_dollars_fp": [[f"{yes_bid:.4f}", "10"]],
                    "no_dollars_fp": [[f"{no_bid:.4f}", "10"]]}}


def _book_at(mon, yes_bid, no_bid, t):
    """Set the monitor's book for TK directly and evaluate it (synthetic states for the V0 rule)."""
    b = FM.BK.Book(TK)
    b.apply_snapshot({"market_ticker": TK, "yes_dollars_fp": [[f"{yes_bid:.4f}", "10"]],
                      "no_dollars_fp": [[f"{no_bid:.4f}", "10"]]}, t)
    mon.books[TK] = b
    mon._evaluate(TK, t, t)


def test_yes_ask_rise_with_flat_no_ask_records_three_horizons(tmp_path):
    ledger = tmp_path / "flip.jsonl"
    mon = FM.Monitor(record_dir=tmp_path, ledger=ledger)
    t0 = CLOSE - 900
    _book_at(mon, 0.39, 0.59, t0)        # YES ask 0.41, NO ask 0.61
    _book_at(mon, 0.39, 0.57, t0 + 6)    # YES ask 0.43 (+2c), NO ask 0.61 (flat)
    assert mon.counts["candidates"] == 1
    assert len(ledger.read_text(encoding="utf-8").strip().splitlines()) == 3   # horizons 10, 15, 20


def test_opposite_side_confirmation_blocks_candidate(tmp_path):
    mon = FM.Monitor(record_dir=tmp_path, ledger=tmp_path / "f.jsonl")
    t0 = CLOSE - 900
    _book_at(mon, 0.39, 0.59, t0)        # YES ask 0.41, NO ask 0.61
    _book_at(mon, 0.37, 0.57, t0 + 6)    # YES ask 0.43 (+2c) but NO ask 0.63 (+2c): both rose, no candidate
    assert mon.counts["candidates"] == 0


def test_cooldown_suppresses_repeat_episode(tmp_path):
    mon = FM.Monitor(record_dir=tmp_path, ledger=tmp_path / "f.jsonl", cooldown_s=10.0)
    t0 = CLOSE - 900
    _book_at(mon, 0.39, 0.59, t0)
    _book_at(mon, 0.39, 0.57, t0 + 6)    # candidate recorded
    _book_at(mon, 0.39, 0.55, t0 + 8)    # same side rises again 2 s later: inside cooldown
    assert mon.counts["candidates"] == 1


def test_expired_market_is_rejected_not_evaluated(tmp_path):
    mon = FM.Monitor(record_dir=tmp_path, ledger=tmp_path / "f.jsonl")
    mon._apply(_snap(CLOSE + 5, 0.39, 0.59), now=CLOSE + 5)
    assert mon.counts["candidates"] == 0 and mon.counts["rejected_expired"] >= 1


def test_refused_when_recorded_too_late(tmp_path):
    ledger = tmp_path / "f.jsonl"
    rule_hit = {"abstain": False, "away_from": "yes", "rise_c": 1.2, "opp_move_c": 0.1, "band": "1-3c"}
    try:
        FR.record_candidate(ledger, TK, 1000.0, rule_hit, now=1000.0 + FR.MAX_RECORD_LAG_S + 5)
        raised = False
    except LG.LedgerRefused:
        raised = True
    assert raised and not ledger.exists()


def test_cooldown_suppresses_duplicate_episode(tmp_path):
    mon = FM.Monitor(record_dir=tmp_path, ledger=tmp_path / "f.jsonl", cooldown_s=10.0)
    mon.last_candidate[(TK, "yes")] = CLOSE - 900
    assert mon.counts["candidates"] == 0


def test_tail_reads_only_new_bytes(tmp_path):
    rec = tmp_path / "ws_1.jsonl.gz.partial"
    import zlib
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    first = comp.compress(b'{"type": "ticker", "received_at": 1.0, "msg": {}}\n') + comp.flush(zlib.Z_SYNC_FLUSH)
    rec.write_bytes(first)
    tail = FM.Tail(rec)
    assert [r["type"] for r in tail.read_new_lines()] == ["ticker"]
    second = comp.compress(b'{"type": "connected", "received_at": 2.0, "msg": {}}\n') + comp.flush(zlib.Z_SYNC_FLUSH)
    with open(rec, "ab") as fh:
        fh.write(second)
    assert [r["type"] for r in tail.read_new_lines()] == ["connected"]


def test_tail_follows_rotation_rename_without_losing_offset(tmp_path):
    import zlib
    part = tmp_path / "ws_5.jsonl.gz.partial"
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    part.write_bytes(comp.compress(b'{"type": "ticker", "received_at": 1.0, "msg": {}}\n') + comp.flush(zlib.Z_SYNC_FLUSH))
    tail = FM.Tail(part)
    assert [r["type"] for r in tail.read_new_lines()] == ["ticker"]
    done = comp.compress(b'{"type": "connected", "received_at": 2.0, "msg": {}}\n') + comp.flush(zlib.Z_FINISH)
    with open(part, "ab") as fh:
        fh.write(done)
    part.rename(tmp_path / "ws_5.jsonl.gz")          # the recorder's rotation
    assert [r["type"] for r in tail.read_new_lines()] == ["connected"]
    assert tail.path.name == "ws_5.jsonl.gz"
