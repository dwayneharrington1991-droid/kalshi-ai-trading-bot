from argparse import Namespace
from contextlib import closing
import gzip
import json
import sqlite3

import pytest

import export_road94_kalshi_recordings as exporter
from research_road90 import phase_quotes
from research_sledgehammer_cohort import Registry, registry
from tests.test_research_road94_kalshi_intake import MODEL, fixture
from tests.test_research_road90_official_settlement import CLOSE, OPEN, iso


def book_record(ticker, offset, sequence, *, clock=True, size="2.25"):
    msg = {"market_ticker": ticker, "yes_dollars_fp": [[".40", size]],
           "no_dollars_fp": [[".58", "3.5"]]}
    if clock:
        msg["ts_ms"] = int((OPEN + offset - .125) * 1000)
    return {"type": "orderbook_snapshot", "received_at": OPEN + offset, "sid": 1,
            "seq": sequence, "seq_status": "ok", "msg": msg}


def put(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return exporter.file_sha(path)


def packet(tmp, *, clock=True, fee_bytes=b"synthetic fee document"):
    _, market = fixture()
    ticker = market["market_metadata"]["ticker"]
    fee_dir = tmp / "fees"
    fee_dir.mkdir()
    fee = fee_dir / "draft"
    fee.write_bytes(fee_bytes)
    fee_sha = exporter.file_sha(fee)
    fee.rename(fee_dir / fee_sha)
    market["fees"]["schedule_sha256"] = fee_sha

    plan = tmp / "registry.json"
    plan_sha = put(plan, {"schema": "sledgehammer-cohort.v1", "registered_at": iso(OPEN - 900),
                         "protected_windows": {"fixture": [iso(OPEN - 3600), iso(OPEN - 2700)]},
                         "windows": {"fit": [iso(OPEN), iso(CLOSE)],
                                     "calibration": [iso(CLOSE + 900), iso(CLOSE + 1800)],
                                     "prospective": [iso(CLOSE + 2700), iso(CLOSE + 3600)]},
                         "road94_price_path": {"models": {"book": MODEL}}})
    raw = tmp / "ws_1800000000.jsonl.gz"
    with gzip.open(raw, "wt", encoding="utf-8") as stream:
        for row in (book_record(ticker, 3, 1, clock=clock), book_record(ticker, 4, 2, clock=clock)):
            stream.write(json.dumps(row) + "\n")
    sources = tmp / "sources.json"
    sha = put(sources, {"schema": "road94-recording-source/1", "registry_sha256": plan_sha, "phase": "fit",
                        "files": [{"file": raw.name, "first_eligible": iso(OPEN), "end_exclusive": iso(CLOSE),
                                   "bytes": raw.stat().st_size, "sha256": exporter.file_sha(raw)}]})
    official = tmp / "official.json"
    ev = put(official, {"schema": "road94-official-input/1", "registry_sha256": plan_sha,
                        "phase": "fit", "markets": {ticker: market}})
    return Namespace(registry=plan, registry_sha256=plan_sha, phase="fit", sources=sources, sources_sha256=sha,
                     recordings=tmp, official_evidence=official, official_evidence_sha256=ev,
                     fee_schedules=fee_dir, out=tmp / "export")


def test_streaming_export_is_consumable_by_existing_pr46_intake(tmp_path):
    args = packet(tmp_path)
    report = exporter.export(args, CLOSE + 60)
    plan = registry(args.registry, args.registry_sha256)
    market, = phase_quotes(args.out, report["quotes_sha256"], plan, "fit")
    row = market["rows"][0]
    assert row["event_t"] == 2.875 and row["receipt_t"] == row["t"] == 3 and row["quote_age"] == 0
    assert (row["ub"], row["ua"], row["ubs"], row["uas"]) == (.4, .42, 2.25, 3.5)
    assert (row["db"], row["da"], row["dbs"], row["das"]) == (.58, .6, 3.5, 2.25)
    assert report["coverage"]["bound_predictions"] == 1
    before = exporter.file_sha(args.out / "manifest.json")
    with pytest.raises(FileExistsError):
        exporter.export(args, CLOSE + 60)
    assert exporter.file_sha(args.out / "manifest.json") == before
    args.out = tmp_path / "second-export"
    assert exporter.export(args, CLOSE + 60)["quotes_sha256"] == before


def test_missing_exchange_clock_never_falls_back_to_local_receipt(tmp_path):
    args = packet(tmp_path, clock=False)
    with pytest.raises(ValueError, match="lacks eligible two-clock"):
        exporter.export(args, CLOSE + 60)
    assert not args.out.exists()


def test_modified_fee_or_source_archive_is_refused_before_publication(tmp_path):
    args = packet(tmp_path)
    schedule, = args.fee_schedules.iterdir()
    original = schedule.read_bytes()
    schedule.write_bytes(b"modified")
    with pytest.raises(ValueError, match="digest mismatch"):
        exporter.export(args, CLOSE + 60)
    schedule.write_bytes(original)
    raw, = tmp_path.glob("ws_*.gz")
    payload = raw.read_bytes()
    raw.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
    with pytest.raises(ValueError, match="recording digest mismatch"):
        exporter.export(args, CLOSE + 60)
    assert not args.out.exists()


def test_reserved_windows_rejected_before_opening_sources():
    fit = exporter.span(exporter.FLIP_90301)
    plan = Registry("x", {"fit": fit}, fit[0] - 1)
    with pytest.raises(ValueError, match="reserved"):
        exporter.checked_phase(plan, "fit", fit[1] + 1)


def test_gap_does_not_bridge_pre_and_post_snapshot_quotes(monkeypatch):
    ticker = "KXBTC15M-EXAMPLE"
    events = [book_record(ticker, 3, 1), book_record(ticker, 4, 3),
              {"type": "gap_invalidated", "received_at": OPEN + 4},
              book_record(ticker, 5, 4), book_record(ticker, 9, 5)]
    monkeypatch.setattr(exporter, "raw_records", lambda *a: iter(events))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE quotes (ticker TEXT, t REAL, row TEXT, PRIMARY KEY(ticker,t))")
        counts = exporter.replay([(None, None, OPEN, CLOSE)], {ticker: (OPEN, CLOSE, 1.)}, db)
        assert db.execute("SELECT t FROM quotes ORDER BY t").fetchall() == [(3.,), (9.,)]
    assert counts["sequence_breaks"] == 1
    assert counts["resync_gap_rows_omitted"] == 1


def test_future_exchange_clock_cannot_seed_a_later_valid_delta(monkeypatch):
    ticker = "KXBTC15M-EXAMPLE"
    future = book_record(ticker, 4, 2)
    future["msg"]["ts_ms"] = (OPEN + 40) * 1000
    delta = book_record(ticker, 9, 3)
    delta["type"] = "orderbook_delta"
    delta["msg"].update(side="yes", price_dollars=".40", delta_fp="2")
    events = [book_record(ticker, 3, 1), future, delta, book_record(ticker, 10, 4)]
    monkeypatch.setattr(exporter, "raw_records", lambda *a: iter(events))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE quotes (ticker TEXT, t REAL, row TEXT, PRIMARY KEY(ticker,t))")
        counts = exporter.replay([(None, None, OPEN, CLOSE)], {ticker: (OPEN, CLOSE, 1.)}, db)
        assert db.execute("SELECT t FROM quotes ORDER BY t").fetchall() == [(3.,), (10.,)]
    assert counts["outside_or_future_exchange_clock"] == 1
