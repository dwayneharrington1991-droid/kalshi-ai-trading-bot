"""Watchdog: alerts only on state changes, bounded restarts, never restarts during a deploy or without a snapshot."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import watchdog_8768 as wd  # noqa: E402


def test_alerts_only_after_two_bad_runs_and_once_per_incident():
    s = {}
    m, s = wd.evaluate({"disk space": (False, "3 GB free")}, s)
    assert m == []                                                    # first bad run: no message
    m, s = wd.evaluate({"disk space": (False, "3 GB free")}, s)
    assert m == ["PROBLEM: disk space - 3 GB free"]
    m, s = wd.evaluate({"disk space": (False, "2 GB free")}, s)
    assert m == []                                                    # no repeats while still failing
    m, s = wd.evaluate({"disk space": (True, "9 GB free")}, s)
    assert m == ["RECOVERED: disk space"]
    m, s = wd.evaluate({"disk space": (True, "9 GB free")}, s)
    assert m == []


def test_one_blip_never_alerts():
    s = {}
    _, s = wd.evaluate({"x": (False, "blip")}, s)
    m, s = wd.evaluate({"x": (True, "")}, s)
    assert m == []


def test_restart_waits_one_run_respects_deploys_snapshot_and_limit():
    t = 1_000_000.0
    a, s = wd.restart_decision(False, {}, False, True, t)
    assert a == "WAIT"                                                # down once: wait for confirmation
    a, s2 = wd.restart_decision(False, s, True, True, t + 120)
    assert a == "DEPLOY_RUNNING"                                      # never during a guarded deploy
    a, s = wd.restart_decision(False, s, False, False, t + 120)
    assert a == "NO_SNAPSHOT"
    s = {}
    for i in range(wd.MAX_RESTARTS):
        _, s = wd.restart_decision(False, s, False, True, t + i * 600)
        a, s = wd.restart_decision(False, s, False, True, t + i * 600 + 120)
        assert a == "RESTART"
    _, s = wd.restart_decision(False, s, False, True, t + 4000)
    a, s = wd.restart_decision(False, s, False, True, t + 4120)
    assert a == "LIMIT"                                               # bounded: no restart loop
    a, s = wd.restart_decision(False, s, False, True, t + wd.RESTART_WINDOW_H * 3600 + 2000)
    assert a in ("WAIT", "RESTART")                                   # window expired: may try again
    a, s = wd.restart_decision(True, s, False, True, t + 30000)
    assert a == "NONE" and s["down_runs"] == 0


def test_watchdog_never_touches_trading_models_or_journal():
    code = (ROOT / "scripts/watchdog_8768.py").read_text(encoding="utf-8")
    for forbidden in ("place_order", "cancel_order", "create_order", "8765", "upgraded-live-8768.db\"", "DELETE", "DROP"):
        assert forbidden not in code, forbidden


def test_disk_alert_gives_days_of_warning():
    assert wd.LIMITS["disk_free_gb"] >= 12.0          # journal grows ~4 GB/day: alert with ~3 days to act


def test_deployment_guard_holds_both_locks_and_releases_on_contention(tmp_path):
    deploy, jobs = tmp_path / "deploy.lock", tmp_path / "jobs.lock"
    with wd.deployment_guard((deploy, jobs)) as acquired:
        assert acquired
        for path in (deploy, jobs):
            with wd.deployment_guard((path,)) as other:
                assert not other
    with wd.deployment_guard((jobs,)) as acquired:
        assert acquired
        with wd.deployment_guard((deploy, jobs)) as other:
            assert not other
        with wd.deployment_guard((deploy,)) as other:
            assert other


def test_disk_urgent_escalates_separately_from_the_12gb_warning():
    h = 3600
    st, t = {}, 1_000_000.0
    checks, st = wd.disk_checks(11.0, st, t)                # below 12 GB: warning, no urgency yet
    assert checks["disk space"][0] is False and checks["disk exhaustion URGENT"][0] is True
    checks, st = wd.disk_checks(9.0, st, t + 12 * h)        # 4 GB/day measured -> 2.25 days left
    assert checks["disk exhaustion URGENT"][0] is True
    assert "2.2 days left at 4.0 GB/day" in checks["disk space"][1] or "2.3 days" in checks["disk space"][1]
    checks, st = wd.disk_checks(5.0, st, t + 36 * h)        # 4 GB/day -> 1.25 days left
    assert checks["disk exhaustion URGENT"][0] is False
    assert "expand the boot volume" in checks["disk exhaustion URGENT"][1]
    msgs = []
    s2 = {}
    for _ in range(2):
        m, s2 = wd.evaluate(checks, s2)
        msgs += m
    assert any(m.startswith("PROBLEM: disk exhaustion URGENT") for m in msgs)
    assert any(m.startswith("PROBLEM: disk space") for m in msgs)


def test_disk_urgent_by_absolute_floor_without_history():
    checks, st = wd.disk_checks(5.5, {}, 0.0)
    assert checks["disk exhaustion URGENT"][0] is False
    checks, st = wd.disk_checks(20.0, {}, 0.0)
    assert checks["disk exhaustion URGENT"][0] is True and checks["disk space"][0] is True


def test_disk_history_is_bounded():
    st = {}
    for i in range(2000):
        _, st = wd.disk_checks(50.0, st, i * 120.0)          # a run every 2 min for ~2.8 days
    assert len(st["disk_history"]) <= wd.DISK_HISTORY_S // wd.DISK_SAMPLE_S + 1
