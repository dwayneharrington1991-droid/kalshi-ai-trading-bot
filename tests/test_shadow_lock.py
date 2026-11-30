"""Shadow lock: append-only, one line per market, only before the close, null (not zero) on incomplete inputs."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT / "research_artifacts" / "cand2"))
sklearn = pytest.importorskip("sklearn")
import shadow_lock as sl  # noqa: E402


def test_watch_loads_the_pinned_artifact_only_once_across_polls(tmp_path, monkeypatch):
    journal = tmp_path / "journal.db"
    for path, sql in (
        (tmp_path / "sent.sqlite3", "CREATE TABLE openings(ticker, opens_at, closes_at, live_up, kind)"),
        (journal, "CREATE TABLE opening_input_snapshots(ticker, opens_at, mode, finalized)"),
        (tmp_path / "orderbook_research.sqlite3", "CREATE TABLE unused(x)"),
    ):
        with sqlite3.connect(path) as db:
            db.execute(sql)
    loaded, polls = [], []

    def load():
        loaded.append(True)
        return {}

    deadline_clock = iter([0, .02, .04, .06])
    monkeypatch.setattr(sl, "HOME", tmp_path)
    monkeypatch.setattr(sl.ind1_status, "JOURNAL", journal)
    monkeypatch.setattr(sl.cand2_status, "load_models", load)
    monkeypatch.setattr(sl, "locked_tickers", lambda *args: set())
    monkeypatch.setattr(sl, "time", type("FixtureClock", (), {
        "monotonic": staticmethod(lambda: next(deadline_clock)), "sleep": staticmethod(polls.append),
    }))
    assert sl.watch(.05, poll=.01) == 0
    assert len(polls) == 2
    assert len(loaded) == 1


def test_incomplete_inputs_are_null_with_a_reason_not_zero():
    class M:                                             # stand-in models: CAL1 identity, GBX1 unused
        pass
    out = sl.candidates({}, None, None, {"cal1": None, "gbx1": None})
    assert out["IND1"]["p_up"] is None and out["CAL1"]["p_up"] is None and out["GBX1"]["p_up"] is None
    assert "reason" in out["IND1"] and "reason" in out["CAL1"] and "order flow" in out["GBX1"]["reason"]


def test_locked_tickers_reads_the_append_only_log(tmp_path):
    p = tmp_path / "locks.jsonl"
    p.write_text(json.dumps({"ticker": "A"}) + "\n" + json.dumps({"ticker": "B"}) + "\n")
    assert sl.locked_tickers(p) == {"A", "B"}
    assert sl.locked_tickers(tmp_path / "missing.jsonl") == set()


def test_report_counts_only_first_lock_recorded_before_close(tmp_path):
    import shadow_lock_report as rep
    p = tmp_path / "locks.jsonl"
    rows = [{"ticker": "A", "recorded_at": "2026-11-29T07:16:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"},
            {"ticker": "A", "recorded_at": "2026-11-29T07:18:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"},
            {"ticker": "B", "recorded_at": "2026-11-29T07:31:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"}]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    locks, late = rep.valid_locks(p)
    assert [r["ticker"] for r in locks] == ["A"] and locks[0]["recorded_at"].startswith("2026-11-29T07:16") and late == 1


def _lock(t, rec, p=0.6, ai1=0.51, cutoff="2026-11-29T07:14:59+00:00", flow=None):
    r = {"ticker": t, "opens_at": "2026-11-29T07:15:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00",
         "recorded_at": rec, "ai1_recorded_p_up": ai1,
         "candidates": {"IND1": {"p_up": p}, "CAL1": {"p_up": None}, "GBX1": {"p_up": 0.5}},
         "timing": {"ai1_input_cutoff": cutoff, "ai1_generated_at": "2026-11-29T07:15:02+00:00"}}
    if flow:
        r["timing"]["flow_last_row_at"] = flow
    return r


def test_timing_classes_separate_opening_live_delayed_late_and_invalid():
    import shadow_lock_report as rep
    assert rep.classify(_lock("A", "2026-11-29T07:15:05+00:00")) == "OPENING_LIVE"
    assert rep.classify(_lock("A", "2026-11-29T07:16:01+00:00")) == "DELAYED_FROZEN"
    assert rep.classify(_lock("A", "2026-11-29T07:30:00+00:00")) == "LATE"
    assert rep.classify(_lock("A", "2026-11-29T07:15:05+00:00", cutoff="2026-11-29T07:15:01+00:00")) == "INVALID_TIMING"
    assert rep.classify(_lock("A", "2026-11-29T07:15:05+00:00", cutoff=None)) == "INVALID_TIMING"
    assert rep.classify(_lock("A", "2026-11-29T07:15:05+00:00", flow={"coinbase": "2026-11-29T07:15:01+00:00"})) == "INVALID_TIMING"
    v1 = _lock("A", "2026-11-29T07:15:05+00:00"); v1.pop("timing")      # v1 lock: timestamps come from the journal
    assert rep.classify(v1) == "INVALID_TIMING"
    assert rep.classify(v1, {"ai1_input_cutoff": "2026-11-29T07:14:59.9+00:00"}) == "OPENING_LIVE"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.1, 1.2, True, "0.6"])
def test_invalid_probabilities_are_excluded_and_counted_never_nan(bad):
    import math
    import shadow_lock_report as rep
    rows = [_lock("A", "2026-11-29T07:15:05+00:00", p=bad), _lock("B", "2026-11-29T07:15:05+00:00", p=0.7)]
    out = rep.score_class(rows, {"A": "UP", "B": "UP"}, {})
    ind1 = out["candidates"]["IND1"]
    assert ind1["n"] == 1 and ind1["invalid"] == 1 and ind1["missing"] == 0
    assert math.isfinite(ind1["candidate"]["brier"]) and math.isfinite(ind1["candidate"]["log_loss"])
    assert out["candidates"]["CAL1"] == {"n": 0, "invalid": 0, "missing": 2}
    assert rows[0]["candidates"]["IND1"]["p_up"] is bad                  # original prediction untouched


def test_kalshi_benchmark_missing_stale_malformed_and_future_quotes():
    import shadow_lock_report as rep
    cut = "2026-11-29T07:15:02+00:00"
    assert rep.kalshi_at([], cut)[0] == "MISSING"
    assert rep.kalshi_at([("2026-11-29T07:15:03+00:00", .5, .51)], cut)[0] == "MISSING"   # after the call: never used
    assert rep.kalshi_at([("2026-11-29T07:14:50+00:00", .5, .51)], cut)[0] == "STALE"
    assert rep.kalshi_at([("2026-11-29T07:15:01+00:00", .6, .5)], cut)[0] == "MALFORMED"
    assert rep.kalshi_at([("2026-11-29T07:15:01+00:00", None, .5)], cut)[0] == "MALFORMED"
    assert rep.kalshi_at([("2026-11-29T07:15:01+00:00", .5, .51)], None)[0] == "NO_CUTOFF"
    s, p, age = rep.kalshi_at([("2026-11-29T07:14:58+00:00", .4, .41), ("2026-11-29T07:15:01+00:00", .52, .53)], cut)
    assert s == "OK" and abs(p - .525) < 1e-12 and age == 1.0


def test_kalshi_benchmark_is_paired_on_identical_markets():
    import shadow_lock_report as rep
    rows = [_lock("A", "2026-11-29T07:15:05+00:00", p=.7), _lock("B", "2026-11-29T07:15:05+00:00", p=.3)]
    k = {"A": ("OK", .55, 1.0), "B": ("STALE", None, 9.0)}
    out = rep.score_class(rows, {"A": "UP", "B": "DOWN"}, k)
    kb = out["candidates"]["IND1"]["kalshi_benchmark"]
    assert kb["paired_n"] == 1 and kb["kalshi"]["n"] == 1 and out["kalshi"]["coverage"] == 1
    assert out["kalshi"]["status_counts"] == {"OK": 1, "STALE": 1}


def test_watch_targets_the_next_opening_when_started_just_before_it():
    from datetime import datetime, timezone
    q = lambda s: sl.target_quarter(datetime.fromisoformat(s)).isoformat()
    assert q("2026-11-29T17:59:00+00:00") == "2026-11-29T18:00:00+00:00"
    assert q("2026-11-29T18:00:05+00:00") == "2026-11-29T18:00:00+00:00"
    assert q("2026-11-29T18:03:00+00:00") == "2026-11-29T18:00:00+00:00"
    assert q("2026-11-29T18:13:00+00:00") == "2026-11-29T18:00:00+00:00"


def test_due_openings_uses_the_frozen_journal_record_before_the_ledger_row(tmp_path):
    import sqlite3
    from datetime import datetime, timezone
    a = sqlite3.connect(tmp_path / "a.db")
    a.execute("CREATE TABLE openings(ticker, opens_at, closes_at, live_up, kind)")
    a.execute("INSERT INTO openings VALUES('OLD','2026-11-29T18:15:00+00:00','2026-11-29T18:30:00+00:00',.5,'READY')")
    j = sqlite3.connect(tmp_path / "j.db")
    j.execute("CREATE TABLE opening_input_snapshots(mode, ticker, opens_at, captured_at, finalized, payload)")
    j.execute("INSERT INTO opening_input_snapshots VALUES(?, 'NEW', '2026-11-29T18:30:00+00:00', 'x', 1, '{}')", (sl.MODE,))
    j.execute("INSERT INTO opening_input_snapshots VALUES(?, 'OLD', '2026-11-29T18:15:00+00:00', 'x', 1, '{}')", (sl.MODE,))
    now = datetime(2026, 11, 29, 18, 30, 4, tzinfo=timezone.utc)
    rows = {r[0]: r for r in sl.due_openings(a, j, "2026-11-29T18:20:04+00:00", now)}
    assert rows["NEW"] == ("NEW", "2026-11-29T18:30:00+00:00", "2026-11-29T18:45:00+00:00", None, "journal")
    assert "OLD" not in rows                              # outside the window for both sources
    rows = {r[0]: r for r in sl.due_openings(a, j, "2026-11-29T18:15:00+00:00", now)}
    assert rows["OLD"][4] == "ledger"                     # ledger row kept as the source when it exists
