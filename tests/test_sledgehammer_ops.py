import pytest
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


T0 = 1_796_500_000.0


def test_desktop_messages_forwarded_once_and_silence_alerted(tmp_path, monkeypatch):
    import json as _json
    sent = []
    monkeypatch.setattr(ops, "notify", lambda st, key, text, now: sent.append((key, text)))
    p = tmp_path / "desk.json"
    monkeypatch.setattr(ops, "DESKTOP_STATUS", p)
    p.write_text(_json.dumps({"at": T0, "messages": [{"id": "1", "text": "freeze done"}]}))
    st = {}
    ops.forward_desktop(st, T0 + 100)
    ops.forward_desktop(st, T0 + 200)
    assert [k for k, _ in sent] == ["desktop-1"]                    # once
    ops.forward_desktop(st, T0 + 2 * 3600 + 1)
    assert sent[-1][0] == "desktop-silent"
    ops.forward_desktop(st, T0 + 3 * 3600)
    assert [k for k, _ in sent].count("desktop-silent") == 1       # no spam


def test_stale_collector_is_restarted_then_limited(monkeypatch, tmp_path):
    monkeypatch.setattr(ops, "LOG", tmp_path / "log")
    monkeypatch.setattr(ops, "OPS", tmp_path)
    sent, calls = [], []
    monkeypatch.setattr(ops, "notify", lambda st, key, text, now: sent.append(key))
    monkeypatch.setattr(ops, "newest", lambda kind, target, now: (now - 5000) if target[-1] == "coinbase" else now)

    def fake_sh(*cmd, timeout=60):
        calls.append(cmd)
        return 0, "active" if cmd[:2] == ("systemctl", "is-active") else ""
    monkeypatch.setattr(ops, "sh", fake_sh)
    st, t = {}, T0
    for k in range(5):
        ops.health(st, t + k * 1000)
    restarts = [c for c in calls if "restart" in c]
    assert len(restarts) == 3 and all(c[-1] == "kalshi-orderbook" for c in restarts)
    assert sent.count("restart-kalshi-orderbook") == 3 and sent.count("restart-limit-kalshi-orderbook") == 1


def test_disk_history_resets_after_authorized_cleanup(tmp_path, monkeypatch):
    import collections
    monkeypatch.setattr(ops, "OPS", tmp_path)
    monkeypatch.setattr(ops, "LOG", tmp_path / "log")
    monkeypatch.setattr(ops, "BLOCK_FLAG", tmp_path / "BLOCK")
    monkeypatch.setattr(ops, "notify", lambda *a: None)
    U = collections.namedtuple("U", "total used free")
    st = {"disk_samples": [[T0 - 7200, 120e9], [T0 - 3600, 120.1e9]], "storage_level": "CRITICAL",
          "journal_samples": [[T0 - 4 * 3600, 61e9], [T0, 61.4e9]]}
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda p: U(133e9, 76e9, 57e9))
    info = ops.storage(st, T0)
    assert st["disk_samples"] == [[T0, 76e9]] and info["level"] == "OK"
    assert info["days_to_full"] is not None                  # projected from journal growth meanwhile


def test_done_marker_needs_matching_phase_and_complete_files(tmp_path, monkeypatch):
    import hashlib
    import json

    monkeypatch.setattr(ops, "EXPORTS", tmp_path)
    phase = tmp_path / "fit"
    phase.mkdir()
    (phase / "quotes").mkdir()
    files = {}
    for path in (phase / "quotes" / "manifest.json", phase / "quotes" / "kalshi.jsonl.gz"):
        path.write_bytes(b"x")
        files[path.relative_to(phase).as_posix()] = {"bytes": 1}
    plan = {**PLAN, "code_commit": "synthetic"}
    marker = {"schema": "sledgehammer-phase-export.v1", "phase": "fit", "registry_sha256": ops.REGISTRY_SHA,
              "code_commit": "synthetic", "since": PLAN["windows"]["fit"][0],
              "until_exclusive": PLAN["windows"]["fit"][1], "files": files}
    raw = json.dumps(marker).encode()
    (phase / "phase_manifest.json").write_bytes(raw)
    (phase / "DONE").write_text(hashlib.sha256(raw).hexdigest())
    assert ops.completed_phase(plan, "fit")
    (phase / "quotes" / "kalshi.jsonl.gz").write_bytes(b"truncated or replaced")
    with pytest.raises(ValueError, match="missing or incomplete"):
        ops.completed_phase(plan, "fit")
    assert (phase / "DONE").exists()


def test_export_refuses_to_backfill_after_earliest_source_retention_expires():
    lo = ops.epoch(PLAN["windows"]["prospective"][0])
    assert not ops.phase_due(PLAN, "prospective", lo + 7 * 86400, set())


def test_invalid_marker_alert_is_rate_limited(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "notify", lambda st, key, text, now: sent.append(key))
    monkeypatch.setattr(ops, "registry_plan", lambda: {**PLAN, "code_commit": "synthetic"})
    monkeypatch.setattr(ops, "EXPORTS", tmp_path)
    monkeypatch.setattr(ops, "LOG", tmp_path / "log")
    (tmp_path / "fit").mkdir()
    (tmp_path / "fit" / "DONE").write_text("bad")
    (tmp_path / "fit" / "phase_manifest.json").write_text("{}")
    st = {}
    for k in range(4):                                   # four exports ticks, 15 min apart
        ops.exports(st, T0 + 900 * k, {"free_gb": 50.0})
    assert sent.count("export-invalid-fit") == 1
    assert (tmp_path / "fit" / "DONE").read_text() == "bad"


def test_bidshadow2_guard_contains_only_on_sustained_staleness_inside_window(tmp_path, monkeypatch):
    import os
    d = tmp_path / "bidshadow2"
    d.mkdir(mode=0o700)
    sent = []
    monkeypatch.setattr(ops, "BS2_DIR", d)
    monkeypatch.setattr(ops, "LOG", tmp_path / "log")
    monkeypatch.setattr(ops, "notify", lambda st, key, text, now: sent.append(key))
    inside = ops.epoch("2026-12-12T06:00:00Z")
    fresh = lambda: {"generated_at": "2026-12-12T05:59:55Z"}
    stale = lambda: {"generated_at": "2026-12-12T05:50:00Z"}
    st = {}
    assert ops.bidshadow2_guard(st, ops.epoch("2026-12-11T06:00:00Z"), stale) is None       # before the study
    assert ops.bidshadow2_guard(st, inside, fresh) is False
    assert ops.bidshadow2_guard(st, inside, stale) is False                                 # one stale check
    assert ops.bidshadow2_guard(st, inside, fresh) is False and st["bs2_stale_ticks"] == 0  # recovered
    assert ops.bidshadow2_guard(st, inside, stale) is False
    assert ops.bidshadow2_guard(st, inside, stale) is True and sent == ["bidshadow2-contained"]
    if os.name != "nt":
        assert d.stat().st_mode & 0o777 == 0o500
    os.chmod(d, 0o700)


def test_master_v1_recorder_slice_keeps_only_the_phase(tmp_path, monkeypatch):
    import json as _json
    rec = tmp_path / "master_shadow.jsonl"
    rec.write_text("\n".join(_json.dumps({"ts": t, "ticker": "K"}) for t in (99.0, 100.0, 150.5, 200.0)) + "\n")
    monkeypatch.setattr(ops, "RECORDER", rec)
    out = tmp_path / "recorder.jsonl"
    info = ops.recorder_slice(out, 100.0, 200.0)
    assert info["rows"] == 2 and [_json.loads(l)["ts"] for l in out.read_text().splitlines()] == [100.0, 150.5]
    import pytest as _pytest
    with _pytest.raises(RuntimeError, match="no recorder rows"):
        ops.recorder_slice(tmp_path / "empty.jsonl", 300.0, 400.0)


def test_master_v1_completion_requires_recorder(tmp_path, monkeypatch):
    import hashlib, json as _json, pytest as _pytest
    monkeypatch.setattr(ops, "EXPORTS", tmp_path)
    monkeypatch.setattr(ops, "STUDY", "master_v1")
    phase = tmp_path / "fit"
    (phase / "quotes").mkdir(parents=True)
    files = {}
    for rel in ("quotes/manifest.json", "quotes/kalshi.jsonl.gz"):
        (phase / rel).write_bytes(b"x")
        files[rel] = {"bytes": 1}
    plan = {**PLAN, "code_commit": "synthetic"}
    raw = _json.dumps({"schema": "sledgehammer-phase-export.v1", "phase": "fit", "registry_sha256": ops.REGISTRY_SHA,
                       "code_commit": "synthetic", "since": PLAN["windows"]["fit"][0],
                       "until_exclusive": PLAN["windows"]["fit"][1], "files": files}).encode()
    (phase / "phase_manifest.json").write_bytes(raw)
    (phase / "DONE").write_text(hashlib.sha256(raw).hexdigest())
    with _pytest.raises(ValueError, match="recorder"):
        ops.completed_phase(plan, "fit")
    os.chmod(d, 0o700)


def test_age_zero_is_fresh_not_missing():

    assert ops._age({"k": 0}, "k") == 0
    assert ops._age({"k": None}, "k") == 1e9
    assert ops._age({}, "k") == 1e9
