import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sledgehammer_ops as ops  # noqa: E402

PLAN = {"windows": {"fit": ["2026-12-08T00:00:00Z", "2026-12-09T04:00:00Z"],
                    "calibration": ["2026-12-09T04:00:00Z", "2026-12-10T04:00:00Z"],
                    "prospective": ["2026-12-10T10:00:00Z", "2026-12-11T14:00:00Z"]}}


def test_storage_levels_match_owner_thresholds():
    assert [ops.storage_level(x) for x in (25, 20, 14, 15, 10, 9.9, 5, 1)] == \
        ["OK", "WARN", "CRITICAL", "CRITICAL", "BLOCK", "BLOCK", "EMERGENCY", "EMERGENCY"]


def test_growth_and_projection():
    s = [[0, 100e9], [3600, 100.1e9]]
    assert ops.growth_per_day(s) is None                       # < 3 h of samples: no projection
    s = [[0, 100e9], [6 * 3600, 100.5e9]]
    assert round(ops.growth_per_day(s) / 1e9, 3) == 2.0
    assert ops.days_until(14, 10, 2e9) == 2.0 and ops.days_until(14, 10, None) is None


def test_phase_eligibility_never_early_and_development_never_after_prospective_opens():
    e = ops.epoch
    assert not ops.phase_due(PLAN, "fit", e("2026-12-09T04:05:00Z"), set())
    assert ops.phase_due(PLAN, "fit", e("2026-12-09T04:10:00Z"), set())
    assert not ops.phase_due(PLAN, "fit", e("2026-12-09T05:00:00Z"), {"fit"})
    assert ops.phase_due(PLAN, "calibration", e("2026-12-10T04:10:00Z"), set())
    assert not ops.phase_due(PLAN, "calibration", e("2026-12-10T10:00:00Z"), set())
    assert not ops.phase_due(PLAN, "prospective", e("2026-12-11T14:05:00Z"), set())
    assert ops.phase_due(PLAN, "prospective", e("2026-12-11T14:10:00Z"), set())


def test_restart_backoff_is_bounded():
    st = {}
    t = 1000.0
    assert ops.may_restart(st, "u", t)
    st["restarts"]["u"].append(t)
    assert not ops.may_restart(st, "u", t + 600)               # >= 15 min apart
    for k in (1, 2):
        st["restarts"]["u"].append(t + 1000 * k)
    assert not ops.may_restart(st, "u", t + 5000)              # 3 per 6 h
    assert ops.may_restart(st, "u", t + 6 * 3600 + 2001)


def test_table_snapshot_copies_only_the_window(tmp_path):
    src = tmp_path / "s.sqlite3"
    with sqlite3.connect(src) as db:
        db.execute("CREATE TABLE deriv_snapshots(ts REAL, venue TEXT, mark REAL, PRIMARY KEY(venue, ts))")
        db.executemany("INSERT INTO deriv_snapshots VALUES (?,?,?)", [(t, v, 1.0) for t in range(0, 100, 10) for v in "ab"])
    out = tmp_path / "o.sqlite3"
    counts = ops.table_snapshot(src, out, [("deriv_snapshots", "ts", True), ("missing", "ts", False)], 20, 50)
    assert counts == {"deriv_snapshots": 6}
    with sqlite3.connect(out) as db:
        assert db.execute("SELECT MIN(ts), MAX(ts) FROM deriv_snapshots").fetchone() == (20.0, 40.0)
    assert not Path(str(out) + "-wal").exists()


def test_storage_hysteresis_and_single_notice(tmp_path, monkeypatch):
    import collections
    monkeypatch.setattr(ops, "OPS", tmp_path)
    monkeypatch.setattr(ops, "LOG", tmp_path / "log")
    monkeypatch.setattr(ops, "BLOCK_FLAG", tmp_path / "BLOCK")
    sent = []
    monkeypatch.setattr(ops, "notify", lambda st, key, text, now: sent.append(key))
    Usage = collections.namedtuple("U", "total used free")
    st = {}
    for free, expect in ((14.5e9, "CRITICAL"), (15.5e9, "CRITICAL"), (14.0e9, "CRITICAL"), (16.2e9, "WARN"), (9.5e9, "BLOCK")):
        monkeypatch.setattr(ops.shutil, "disk_usage", lambda p, f=free: Usage(133e9, 133e9 - f, f))
        assert ops.storage(st, 1000.0)["level"] == expect
    assert sent == ["storage-CRITICAL", "storage-WARN", "storage-BLOCK"]
    assert (tmp_path / "BLOCK").exists()
