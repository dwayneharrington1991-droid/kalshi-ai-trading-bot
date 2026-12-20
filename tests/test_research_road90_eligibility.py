"""Software-correctness tests for the eligibility check. Synthetic recordings in tmp dirs only."""
import gzip
import json
import os
import subprocess

import pytest
import research_road90_eligibility as E


@pytest.fixture(autouse=True)
def isolate_eligibility_files(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE", tmp_path / "eligibility-cache.json")
    monkeypatch.setattr(E, "EMERGENCY_STOP", tmp_path / "ROAD90_STOP")


def _write(path, rows, gz=False):
    text = "".join(json.dumps(r) + "\n" for r in rows)
    if gz:
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            fh.write(text)
    else:
        path.write_text(text, encoding="utf-8")


def _rows(times, clock=True):
    out = []
    for t in times:
        msg = {"market_ticker": "K"} if not clock else {"market_ticker": "K", "clock": 1}
        out.append({"received_at": t, "type": "orderbook_delta", "msg": msg})
    return out


def test_eligible_when_timing_present_no_gap_no_protected(tmp_path):
    f = tmp_path / "ws_1.jsonl"
    _write(f, _rows([100.0, 110.0, 120.0]))
    r = E.check_file(f, protected=[(500.0, 600.0)])
    assert r["eligible"] and r["venue_timing"] and r["max_gap_s"] == 10.0


def test_gap_over_threshold_makes_ineligible(tmp_path):
    f = tmp_path / "ws_2.jsonl.gz"
    _write(f, _rows([100.0, 100.0 + E.MAX_GAP_S + 5]), gz=True)
    r = E.check_file(f, protected=[])
    assert not r["eligible"] and any("gap" in x for x in r["reasons"])


def test_missing_venue_timing_makes_ineligible(tmp_path):
    f = tmp_path / "ws_3.jsonl"
    _write(f, _rows([100.0, 110.0], clock=False))
    r = E.check_file(f, protected=[])
    assert not r["eligible"] and "no venue timing" in r["reasons"]


def test_protected_overlap_makes_ineligible(tmp_path):
    f = tmp_path / "ws_4.jsonl"
    _write(f, _rows([100.0, 200.0]))
    r = E.check_file(f, protected=[(150.0, 160.0)])
    assert not r["eligible"] and r["protected_overlaps"] == [[150.0, 160.0]]


def test_absent_protected_file_fails_closed(tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "ws_5.jsonl", _rows([100.0, 110.0]))
    res = E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=tmp_path / "missing.json")
    assert res["protected_file_present"] is False
    assert all(not r["eligible"] for r in res["results"])


def test_check_only_does_not_mark_files_seen(tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "ws_6.jsonl", _rows([100.0, 110.0]))
    prot = tmp_path / "p.json"
    prot.write_text("[]", encoding="utf-8")
    st = tmp_path / "s.json"
    E.run(recordings=rec, state_path=st, protected_path=prot, run_evaluations=False)
    assert not st.exists()


def test_monitor_path_runs_no_evaluations_even_with_registry(tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "ws_7.jsonl", _rows([100.0, 110.0]))
    prot = tmp_path / "p.json"
    prot.write_text("[]", encoding="utf-8")
    res = E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=False)
    # R90-111: the registry holds the integrity wrapper. The monitor passes run_evaluations=False, so nothing runs.
    assert res["approved_evaluations_registered"] == ["integrity", "reversal_baseline_120"] and res["evaluations_run"] == []


def test_registered_evaluation_runs_only_on_eligible(tmp_path, monkeypatch):
    rec = tmp_path / "rec"
    rec.mkdir()
    _write(rec / "ws_ok.jsonl", _rows([100.0, 110.0]))
    _write(rec / "ws_gap.jsonl", _rows([100.0, 1000.0]))
    prot = tmp_path / "p.json"
    prot.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(E, "APPROVED_EVALUATIONS", {"probe": lambda p: {"seen": p.name}})  # isolate from the registry
    res = E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=True)
    assert [e["file"] for e in res["evaluations_run"]] == ["ws_ok.jsonl"]


def test_emergency_stop_reads_nothing(tmp_path, monkeypatch):
    stop = tmp_path / "ROAD90_STOP"
    stop.write_text("x", encoding="utf-8")
    monkeypatch.setattr(E, "EMERGENCY_STOP", stop)
    with pytest.raises(E.Stopped, match="emergency"):
        E.run(recordings=tmp_path, state_path=tmp_path / "s.json", protected_path=tmp_path / "p.json")


def test_single_instance_lock(tmp_path):
    lock = tmp_path / "x.lock"
    fd = E.acquire_lock(lock)
    with pytest.raises(E.Stopped, match="another instance"):
        E.acquire_lock(lock)
    E.release_lock(fd, lock)
    fd2 = E.acquire_lock(lock)
    E.release_lock(fd2, lock)


def test_truncated_gzip_is_ineligible_not_a_crash(tmp_path):
    f = tmp_path / "ws_trunc.jsonl.gz"
    good = tmp_path / "good.jsonl.gz"
    _write(good, _rows([100.0, 110.0]), gz=True)
    f.write_bytes(good.read_bytes()[:-12])   # cut the gzip trailer
    r = E.check_file(f, protected=[])
    assert r["eligible"] is False and any("truncated" in x or "unreadable" in x for x in r["reasons"])


def test_stale_lock_from_a_dead_pid_is_recovered(tmp_path, monkeypatch):
    lock = tmp_path / "eligibility.lock"
    lock.write_text("999999", encoding="utf-8")

    def tasklist(command, **kwargs):
        assert command == ["tasklist", "/FI", "PID eq 999999", "/NH", "/FO", "CSV"]
        return subprocess.CompletedProcess(command, 0, "INFO: No tasks are running which match the specified criteria.")

    monkeypatch.setattr(subprocess, "run", tasklist)
    fd = E.acquire_lock(lock)
    E.release_lock(fd, lock)
    assert not lock.exists()


def test_lock_held_by_a_live_pid_is_refused(tmp_path):
    import os
    import research_road90_eligibility as E
    lock = tmp_path / "eligibility.lock"
    lock.write_text(str(os.getpid()))              # this test process is alive
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.exists()


def test_registry_holds_only_the_path_signature_wrapper():
    import research_road90_eligibility as E
    assert set(E.APPROVED_EVALUATIONS) == {"integrity", "reversal_baseline_120"}


def test_registered_evaluation_runs_only_on_eligible_files(tmp_path):
    import research_road90_eligibility as E
    rec = tmp_path / "recordings"
    rec.mkdir()
    (rec / "ws_9.jsonl").write_text("", encoding="utf-8")
    import os, time
    old = time.time() - 3600
    os.utime(rec / "ws_9.jsonl", (old, old))
    protected = tmp_path / "protected.json"
    protected.write_text("[]", encoding="utf-8")
    out = E.run(recordings=rec, state_path=tmp_path / "state.json", protected_path=protected, run_evaluations=True)
    assert out["evaluations_run"] == []  # empty file is not eligible, so nothing runs
    assert out["approved_evaluations_registered"] == ["integrity", "reversal_baseline_120"]


def test_unchanged_finalized_file_is_not_reread_and_changed_file_is_(tmp_path, monkeypatch):
    import os, time
    rec = tmp_path / "rec"; rec.mkdir()
    f = rec / "ws_c.jsonl"; _write(f, _rows([100.0, 110.0]))
    old = time.time() - 7200; os.utime(f, (old, old))
    prot = tmp_path / "p.json"; prot.write_text("[]", encoding="utf-8")
    calls = []
    real = E.check_file
    monkeypatch.setattr(E, "check_file", lambda p, pr: (calls.append(p.name), real(p, pr))[1])
    cache = tmp_path / "c.json"
    E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=False, cache_path=cache)
    E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=False, cache_path=cache)
    assert calls == ["ws_c.jsonl"]  # second pass served from cache
    _write(f, _rows([100.0, 110.0, 120.0])); os.utime(f, (old + 5, old + 5))
    E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=False, cache_path=cache)
    assert calls == ["ws_c.jsonl", "ws_c.jsonl"]  # changed file re-read


def test_active_file_is_never_cached(tmp_path, monkeypatch):
    rec = tmp_path / "rec"; rec.mkdir()
    _write(rec / "ws_a.jsonl", _rows([100.0, 110.0]))
    prot = tmp_path / "p.json"; prot.write_text("[]", encoding="utf-8")
    calls = []
    real = E.check_file
    monkeypatch.setattr(E, "check_file", lambda p, pr: (calls.append(p.name), real(p, pr))[1])
    cache = tmp_path / "c.json"
    for _ in range(2):
        E.run(recordings=rec, state_path=tmp_path / "s.json", protected_path=prot, run_evaluations=False, cache_path=cache)
    assert calls == ["ws_a.jsonl", "ws_a.jsonl"]


def _as_windows(monkeypatch):
    monkeypatch.setattr(E.os, "name", "nt")


def _as_posix(monkeypatch):
    monkeypatch.setattr(E.os, "name", "posix")


def test_windows_lookup_failure_preserves_lock(tmp_path, monkeypatch):
    """Windows: tasklist cannot run -> cannot prove stale -> keep the lock (fail closed)."""
    _as_windows(monkeypatch)
    lock = tmp_path / "eligibility.lock"
    lock.write_text("999999", encoding="utf-8")

    def unavailable(*_args, **_kwargs):
        raise FileNotFoundError("tasklist")

    monkeypatch.setattr(subprocess, "run", unavailable)
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.read_text(encoding="utf-8") == "999999"


def test_windows_tasklist_listing_absent_pid_permits_recovery(tmp_path, monkeypatch):
    _as_windows(monkeypatch)
    lock = tmp_path / "eligibility.lock"
    lock.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: type("R", (), {"stdout": "INFO: No tasks"})())
    fd = E.acquire_lock(lock)
    os.close(fd)
    assert lock.read_text(encoding="utf-8") == str(os.getpid())
    lock.unlink()


def _posix_kill(monkeypatch, behaviour):
    _as_posix(monkeypatch)

    def kill(pid, sig):
        assert sig == 0                      # existence probe only, never a termination signal
        behaviour(pid)
    monkeypatch.setattr(E.os, "kill", kill)


def test_posix_dead_pid_permits_stale_lock_recovery(tmp_path, monkeypatch):
    def gone(pid):
        raise ProcessLookupError()
    _posix_kill(monkeypatch, gone)
    lock = tmp_path / "eligibility.lock"
    lock.write_text("999999", encoding="utf-8")
    fd = E.acquire_lock(lock)
    os.close(fd)
    assert lock.read_text(encoding="utf-8") == str(os.getpid())
    lock.unlink()


def test_posix_live_pid_preserves_lock(tmp_path, monkeypatch):
    _posix_kill(monkeypatch, lambda pid: None)          # signal delivered: process exists
    lock = tmp_path / "eligibility.lock"
    lock.write_text("4242", encoding="utf-8")
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.read_text(encoding="utf-8") == "4242"


def test_posix_permission_denied_preserves_lock(tmp_path, monkeypatch):
    def denied(pid):
        raise PermissionError()
    _posix_kill(monkeypatch, denied)                    # exists, owned by another user
    lock = tmp_path / "eligibility.lock"
    lock.write_text("4242", encoding="utf-8")
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.read_text(encoding="utf-8") == "4242"


def test_posix_unexpected_lookup_failure_preserves_lock(tmp_path, monkeypatch):
    def odd(pid):
        raise OSError("unexpected")
    _posix_kill(monkeypatch, odd)
    lock = tmp_path / "eligibility.lock"
    lock.write_text("4242", encoding="utf-8")
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.read_text(encoding="utf-8") == "4242"


def test_invalid_pid_in_lock_fails_closed(tmp_path, monkeypatch):
    _as_posix(monkeypatch)
    lock = tmp_path / "eligibility.lock"
    lock.write_text("not-a-pid", encoding="utf-8")
    with pytest.raises(E.Stopped):
        E.acquire_lock(lock)
    assert lock.read_text(encoding="utf-8") == "not-a-pid"


def test_dec14_gap_in_verified_list_is_still_protected(tmp_path):
    # 90300: the verified list has an unlisted gap Dec 14 00:00-04:00; the owner rule protects Dec 12-17 as one span.
    import json as _json
    from research_road90_eligibility import load_protected
    p = tmp_path / "protected.json"
    p.write_text(_json.dumps([[1797033600.0, 1797206400.0], [1797220800.0, 1797530400.0]]), encoding="utf-8")
    spans = load_protected(p)
    hour = 1797215068.0  # 2026-12-14T02:24:28Z, the file that was marked eligible
    assert any(a <= hour < b for a, b in spans)
