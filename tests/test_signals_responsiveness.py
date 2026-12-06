"""Bounded history and live HTTP responsiveness during blocked background jobs."""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import threading
from time import perf_counter
from urllib.request import urlopen
from urllib.error import HTTPError

import pytest

from src.signals_display.monitor import Journal, PublicFeed, analyze, utcnow
from src.signals_display.runtime import CachedReport, LatestPayload, RuntimeMeter
from src.signals_display.server import (
    Monitor,
    StartupStatus,
    make_handler,
    make_startup_handler,
    process_prediction_frame,
)
from tests.test_signals_display import NOW
from tests.test_signals_monitor import frame


def test_startup_health_responds_before_database_or_feed_initialization():
    """A stalled initializer must not leave the local health socket silent."""
    from urllib.request import ProxyHandler, build_opener

    startup = StartupStatus("abc123")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_startup_handler(startup))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))
    try:
        with pytest.raises(HTTPError) as captured:
            opener.open(
                f"http://127.0.0.1:{server.server_port}/healthz", timeout=1
            )
        assert captured.value.code == 503
        value = json.load(captured.value)
        assert value["status"] == "STARTING"
        assert value["build_commit"] == "abc123"
        assert value["signals_only"] is True
        assert value["started_at"]
        with opener.open(f"http://127.0.0.1:{server.server_port}/", timeout=1) as response:
            page = response.read()
        assert response.status == 200 and b"Your market prediction helper" in page
        startup.update("INTELLIGENCE", "Opening preserved journals")
        with opener.open(
            f"http://127.0.0.1:{server.server_port}/api/state?view=main", timeout=1
        ) as response:
            state = json.load(response)
        assert state["runtime"]["startup"]["stage"] == "INTELLIGENCE"
        assert state["stale"] is True and state["direction"] == "UNCLEAR"
        assert state["scalp"] == "WAIT"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_startup_failure_reports_exact_stage_without_secret_message():
    startup = StartupStatus("abc123")
    startup.update("SIGNAL_JOURNAL", "Opening preserved journal")
    startup.fail("SIGNAL_JOURNAL", RuntimeError("secret-like exception detail"))
    value = startup.snapshot()
    assert value["stage"] == "FAILED_SIGNAL_JOURNAL"
    assert value["message"] == "Initialization failed: RuntimeError"
    assert "secret-like" not in json.dumps(value)


def test_large_journal_never_builds_missing_indexes_during_live_startup(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "large.db")
    with journal.connect() as db:
        for name in (
            "predictions_mode_id", "btc_engine_contracts_close",
            "scalp_book_mode_id", "scalp_book_ticker_time", "edge_observations_close",
        ):
            db.execute("DROP INDEX IF EXISTS " + name)

    real_stat = Path.stat

    def large_stat(path, *args, **kwargs):
        value = real_stat(path, *args, **kwargs)
        if Path(path) == Path(journal.path):
            from types import SimpleNamespace
            return SimpleNamespace(**{
                name: getattr(value, name) for name in dir(value)
                if name.startswith("st_") and name != "st_size"
            }, st_size=513 * 1024 * 1024)
        return value

    monkeypatch.setattr(Path, "stat", large_stat)
    result = journal.ensure_performance_indexes()
    assert result["status"] == "DEFERRED_LARGE_LIVE_JOURNAL"
    assert "predictions_mode_id" in result["missing"]
    assert "btc_engine_contracts_close" in result["missing"]
    assert "scalp_book_mode_id" in result["missing"]
    assert "scalp_book_ticker_time" in result["missing"]
    assert "edge_observations_close" in result["missing"]
    with journal.read() as db:
        for name in result["missing"]:
            assert db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)
            ).fetchone() is None


def test_large_journal_defers_historical_contract_summary_backfill(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "large-summary.db")
    with journal.connect() as db:
        db.execute(
            """INSERT INTO btc_engine_predictions
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "PUBLIC MARKET DATA",
                "KXBTC15M-LEGACY",
                NOW.isoformat(),
                NOW.isoformat(),
                NOW.isoformat(),
                0.5,
                "test",
                "v1",
                "{}",
            ),
        )
        db.execute("DELETE FROM btc_engine_contracts")
        db.execute(
            "DELETE FROM dashboard_migrations WHERE name=?",
            ("btc_engine_contract_summaries_v1",),
        )

    real_stat = Path.stat

    def large_stat(path, *args, **kwargs):
        value = real_stat(path, *args, **kwargs)
        if Path(path) == Path(journal.path):
            from types import SimpleNamespace

            return SimpleNamespace(
                **{
                    name: getattr(value, name)
                    for name in dir(value)
                    if name.startswith("st_") and name != "st_size"
                },
                st_size=513 * 1024 * 1024,
            )
        return value

    monkeypatch.setattr(Path, "stat", large_stat)
    statements = []
    real_connect = journal.connect

    class Traced:
        def __enter__(self):
            self.context = real_connect()
            self.db = self.context.__enter__()
            self.db.set_trace_callback(statements.append)
            return self.db

        def __exit__(self, *args):
            return self.context.__exit__(*args)

    monkeypatch.setattr(Journal, "connect", lambda self: Traced())
    Journal(journal.path)
    result = journal.ensure_performance_indexes()

    assert result["status"] == "DEFERRED_LARGE_LIVE_JOURNAL"
    assert result["deferred"] == ["btc_engine_contract_summaries"]
    assert not any("GROUP BY" in statement.upper() for statement in statements)
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM btc_engine_contracts").fetchone()[0] == 0


def test_deferred_contract_summary_backfill_is_bounded_resumable_and_read_only(tmp_path):
    journal = Journal(tmp_path / "bounded-summary.db")
    with journal.connect() as db:
        for index in range(5):
            ticker = f"KXBTC15M-LEGACY-{index}"
            for revision in range(index + 1):
                at = (NOW + timedelta(seconds=revision)).isoformat()
                db.execute(
                    "INSERT INTO btc_engine_predictions VALUES (?,?,?,?,?,?,?,?,?)",
                    ("PUBLIC MARKET DATA", ticker, at, at, NOW.isoformat(), 0.5,
                     "test", "v1", '{"immutable":true}'),
                )
        before = db.execute(
            "SELECT COUNT(*),SUM(LENGTH(payload)) FROM btc_engine_predictions"
        ).fetchone()
        db.execute("DELETE FROM btc_engine_contracts")
        db.execute(
            "DELETE FROM dashboard_migrations WHERE name=?",
            ("btc_engine_contract_summaries_v1",),
        )

    first = journal.backfill_contract_summaries(limit=2)
    assert first["status"] == "IN_PROGRESS" and first["processed"] == 2
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM btc_engine_contracts").fetchone()[0] == 2
    for _ in range(10):
        result = journal.backfill_contract_summaries(limit=2)
        if result["status"] == "COMPLETE":
            break
    assert result["status"] == "COMPLETE"
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM btc_engine_contracts").fetchone()[0] == 5
        assert db.execute(
            "SELECT COUNT(*),SUM(LENGTH(payload)) FROM btc_engine_predictions"
        ).fetchone() == before


def test_journal_initialization_never_executes_secondary_index_builds(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "startup.db")
    with journal.connect() as db:
        for name in (
            "btc_engine_contracts_close", "scalp_book_mode_id",
            "scalp_book_ticker_time", "edge_observations_close",
        ):
            db.execute("DROP INDEX IF EXISTS " + name)
    statements = []
    real_connect = journal.connect

    class Traced:
        def __enter__(self):
            self.context = real_connect()
            self.db = self.context.__enter__()
            self.db.set_trace_callback(statements.append)
            return self.db

        def __exit__(self, *args):
            return self.context.__exit__(*args)

    monkeypatch.setattr(Journal, "connect", lambda self: Traced())
    Journal(tmp_path / "startup.db")
    assert not any("CREATE INDEX" in statement.upper() for statement in statements)


def test_slow_historical_readiness_cannot_delay_live_monitor_startup(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "slow-readiness.db")

    def must_not_run_synchronously():
        raise AssertionError("historical readiness ran on the startup thread")

    monkeypatch.setattr(journal, "learning_readiness", must_not_run_synchronously)
    started = perf_counter()
    monitor = Monitor(
        PublicFeed(lambda *_args, **_kwargs: None, multi_venue=False), journal
    )
    assert perf_counter() - started < 1
    assert monitor.readiness["status"] == "CALCULATING_IN_BACKGROUND"
    assert monitor.readiness_at is None


def test_recent_state_restore_is_bounded_by_primary_key_tail(tmp_path):
    journal = Journal(tmp_path / "recent-tail.db")
    with journal.connect() as db:
        for index in range(1500):
            mode = "PUBLIC MARKET DATA" if index >= 300 else "REPLAY / SIMULATED"
            db.execute(
                "INSERT INTO predictions "
                "(mode,ticker,timestamp,direction,scalp,payload) VALUES (?,?,?,?,?,?)",
                (mode, "KXBTC15M-TEST", f"2026-01-01T00:00:{index:04d}+00:00", "UNCLEAR", "WAIT",
                 json.dumps({"reference": {}, "market": None, "model": {}, "estimate": {}})),
            )
    states = journal.recent_states()
    assert len(states) == 1200
    assert all(state["mode"] == "PUBLIC MARKET DATA" for state in states)


def test_report_cache_returns_immediately_and_never_queues_duplicates():
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow():
        calls.append(1)
        started.set()
        assert release.wait(5)
        return {"sample_count": 7}

    cache = CachedReport(slow, interval=60)
    try:
        assert cache.get()["status"] == "CALCULATING"
        assert started.wait(2)
        for _ in range(10):
            assert cache.get()["status"] == "CALCULATING"
        assert len(calls) == 1
        release.set()
        cache.future.result(timeout=2)
        report = cache.get()
        assert report["status"] == "READY" and report["value"]["sample_count"] == 7
        report["value"]["sample_count"] = 0
        assert cache.get()["value"]["sample_count"] == 7
    finally:
        release.set()
        cache.close()


def test_market_mailbox_coalesces_old_frames_without_a_backlog():
    box = LatestPayload()
    for i in range(100):
        box.put({"tick": i})
    sequence, frame = box.get(0)
    assert sequence == 100 and frame == {"tick": 99}
    assert box.get(sequence, timeout=0) == (100, None)


def test_dead_public_collector_is_unhealthy_even_when_prediction_state_still_ticks(tmp_path):
    monitor = Monitor(
        PublicFeed(lambda *_args, **_kwargs: None, multi_venue=False),
        Journal(tmp_path / "worker.db"),
    )

    class Worker:
        def __init__(self, alive): self.alive = alive
        def is_alive(self): return self.alive

    collector, prediction = Worker(True), Worker(True)
    monitor.worker_threads.update(collector=collector, prediction=prediction)
    monitor.worker_event("collector", "started")
    monitor.worker_event("collector", "completed")
    monitor.worker_event("prediction", "started")
    monitor.worker_event("prediction", "completed")
    assert monitor.workers_health()["healthy"] is True

    collector.alive = False
    health = monitor.workers_health()
    assert health["healthy"] is False
    assert health["workers"]["prediction"]["thread_alive"] is True
    assert "collector worker is not alive" in health["reasons"]

    monitor.state_version = 1
    monitor.last_tick = utcnow()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(monitor))
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        with pytest.raises(HTTPError) as captured:
            urlopen(f"http://127.0.0.1:{server.server_port}/healthz", timeout=2)
        assert captured.value.code == 503
        payload = json.load(captured.value)
        assert payload["status"] == "UNHEALTHY"
        assert payload["workers"]["healthy"] is False
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def test_state_version_wait_wakes_immediately_without_database_or_model_work(tmp_path):
    monitor = Monitor(None, Journal(tmp_path / "j.db"))
    observed = []

    def wait():
        observed.append(monitor.wait_for_version(0, 2)[0])

    thread = threading.Thread(target=wait)
    thread.start()
    with monitor.lock:
        monitor.state_version = 1
        monitor.last_tick = NOW
        monitor.lock.notify_all()
    thread.join(timeout=1)
    assert not thread.is_alive()
    assert observed == [1]


def test_runtime_meter_reports_bounded_nearest_rank_percentiles():
    meter = RuntimeMeter()
    for value in range(1, 101):
        meter.observe("total_processing", value)
    for value in range(500):
        meter.observe("http_chart", value)
    meter.observe("untrusted-stage", 999999)
    meter.observe("advanced_analysis", 12.5)
    meter.observe("account_manual_scheduling", 3.5)
    meter.error("journal_indexes", "OperationalError")
    report = meter.latency_summary()
    assert report["total_processing"] == {
        "samples": 100,
        "p50_ms": 50.0,
        "p95_ms": 95.0,
        "p99_ms": 99.0,
        "latest_ms": 100.0,
    }
    assert report["http_chart"]["samples"] == 300
    assert report["http_chart"]["latest_ms"] == 499.0
    assert "untrusted-stage" not in report
    assert report["advanced_analysis"]["latest_ms"] == 12.5
    assert report["account_manual_scheduling"]["latest_ms"] == 3.5
    assert meter.failures()["journal_indexes"]["error_type"] == "OperationalError"


def test_background_learning_status_is_bounded_cached_and_safety_marked(tmp_path):
    status = tmp_path / "latest.json"
    status.write_text(json.dumps({
        "status": "COMPLETE",
        "finished_at": utcnow().isoformat(),
        "automated_trading": "DISABLED",
        "model_promotion_performed": False,
        "stages": {
            "settlement": {"return_code": 0},
            "opening": {"return_code": 0},
            "scalp": {"return_code": 0},
        },
    }))
    monitor = Monitor(
        None, Journal(tmp_path / "journal.db"), learning_status_path=status
    )
    result = monitor.background_learning_status()
    assert result["status"] == "COMPLETE"
    assert result["automated_trading"] == "DISABLED"
    assert result["stale"] is False

    status.write_text(json.dumps({"status": "COMPLETE", "automated_trading": "ENABLED"}))
    result = monitor.background_learning_status()
    assert result["status"] == "STATUS_UNREADABLE"
    assert result["error_type"] == "ValueError"


def test_chart_http_uses_monitor_candle_snapshot_before_first_journal_write(tmp_path):
    monitor = Monitor(None, Journal(tmp_path / "j.db"))
    first = int(NOW.timestamp()) - 60 * 60
    monitor.latest_candles = {
        "source": "Coinbase verified test preload",
        "received_at": NOW.isoformat(),
        "diagnostics": {"status": "READY", "missing_bars": 0},
        "candles": [
            {
                "start": first + index * 60,
                "open": 100 + index,
                "high": 102 + index,
                "low": 99 + index,
                "close": 101 + index,
                "volume": 10 + index,
            }
            for index in range(60)
        ],
    }
    monitor.state["model"] = {
        "developing_candle": {
            "start": int(NOW.timestamp()) // 60 * 60,
            "open": 200.0,
            "high": 202.0,
            "low": 199.0,
            "close": 201.0,
            "volume": None,
            "status": "DEVELOPING",
            "observed_at": NOW.isoformat(),
            "source": "Receipt-time proxy samples; volume unknown",
        }
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(monitor))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(
            f"http://127.0.0.1:{server.server_port}/api/signal-chart?interval=1m&limit=30",
            timeout=2,
        ) as response:
            chart = json.load(response)
        assert chart["status"] == "READY"
        assert len(chart["bars"]) == 30
        assert chart["journal_persistence_pending"] is True
        assert "Verified live Coinbase preload" in chart["source"]
        assert chart["forming_candle"]["status"] == "DEVELOPING"
        assert chart["latest_closed_candle_age_seconds"] >= 0

        with urlopen(
            f"http://127.0.0.1:{server.server_port}/api/signal-chart?interval=3m&limit=30",
            timeout=2,
        ) as response:
            wider = json.load(response)
        bucket = int(NOW.timestamp()) // 180 * 180
        assert wider["forming_candle"]["start"] == bucket
        assert wider["forming_candle"]["interval_seconds"] == 180
        assert wider["forming_candle"]["open"] == 158
        assert wider["forming_candle"]["close"] == 201
        assert all(bar["start"] < bucket for bar in wider["bars"])
        assert wider["latest_bar_start"] == wider["bars"][-1]["start"]

        event = utcnow() - timedelta(seconds=20)
        assert monitor.live_trade_chart.observe({
            "source": "Coinbase BTC/USD stream", "kind": "trade",
            "price": 70123.0, "volume": 0.125, "trade_id": "api-live-1",
            "event_at": event.isoformat(),
            "received_at": (event + timedelta(milliseconds=25)).isoformat(),
            "session_id": "api-test",
        })
        with urlopen(
            f"http://127.0.0.1:{server.server_port}/api/live-chart?limit=30",
            timeout=2,
        ) as response:
            live = json.load(response)
        assert live["status"] == "READY"
        assert live["interval"] == "15s"
        assert live["bars"][-1]["volume"] == 0.125
        assert live["latency"]["event_to_receipt_p50_ms"] == 25.0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_verified_candles_persist_before_optional_intelligence_failure(tmp_path):
    journal = Journal(tmp_path / "j.db")
    monitor = Monitor(None, journal)
    payload = frame()
    first = int(NOW.timestamp()) - 60 * 60
    payload["btc_candles"] = {
        "source": "Coinbase verified test preload",
        "received_at": NOW.isoformat(),
        "diagnostics": {"status": "READY", "missing_bars": 0},
        "candles": [
            {
                "start": first + index * 60,
                "open": 100 + index,
                "high": 102 + index,
                "low": 99 + index,
                "close": 101 + index,
                "volume": 10 + index,
            }
            for index in range(60)
        ],
    }

    def fail_optional(*_args, **_kwargs):
        raise RuntimeError("optional analysis failed")

    monitor.advanced.summarize = fail_optional
    monitor.tick((payload, NOW, NOW, 1.0))
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM btc_candles").fetchone()[0] == 60


def test_ready_preload_reaches_chart_before_prediction_worker_runs(tmp_path):
    """Regression: Oracle had READY 1440 preload but NO_RECORDED_CANDLES."""
    journal = Journal(tmp_path / "j.db")
    monitor = Monitor(None, journal)
    payload = frame()
    first = int(NOW.timestamp()) - 60 * 60
    payload["btc_candles"] = {
        "source": "Coinbase BTC-USD public one-minute candles",
        "received_at": NOW.isoformat(),
        "diagnostics": {"status": "READY", "retained_bars": 60, "missing_bars": 0},
        "candles": [
            {
                "start": first + index * 60,
                "open": 100 + index,
                "high": 102 + index,
                "low": 99 + index,
                "close": 101 + index,
                "volume": 10 + index,
            }
            for index in range(60)
        ],
    }

    # This is the collector handoff. Deliberately do not call monitor.tick().
    assert monitor.accept_candle_batch(payload, NOW) is True
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(monitor))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(
            f"http://127.0.0.1:{server.server_port}/api/signal-chart?interval=1m&limit=30",
            timeout=2,
        ) as response:
            chart = json.load(response)
        assert chart["status"] == "READY"
        assert len(chart["bars"]) == 30
        assert chart["fallback_kind"] is None
        assert chart["journal_persistence_pending"] is False
        assert chart["markers"] == []
        with journal.read() as db:
            assert db.execute("SELECT COUNT(*) FROM btc_candles").fetchone()[0] == 60
            assert db.execute("SELECT COUNT(*) FROM ai_signal_markers").fetchone()[0] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_collector_recovers_exact_gap_from_receipt_proven_journal_without_lookahead(
    tmp_path,
):
    """Regression: live Coinbase APIs returned 1439/1440 for one old minute."""
    journal = Journal(tmp_path / "gap.db")
    monitor = Monitor(None, journal)
    cutoff = int(NOW.timestamp()) // 60 * 60
    first = cutoff - 86400
    missing = first + 317 * 60
    recovered = {
        "start": missing, "open": 90.0, "high": 92.0, "low": 89.0,
        "close": 91.0, "volume": 4.0,
    }
    with journal.connect() as db:
        db.execute(
            "INSERT INTO btc_candles VALUES (?,?,?,?)",
            (
                "Coinbase Exchange BTC-USD one-minute gap fill", missing,
                json.dumps(recovered), (NOW - timedelta(hours=1)).isoformat(),
            ),
        )
        # A second gap exists only as a post-cutoff receipt and must not leak in.
        future_start = first + 318 * 60
        future = {**recovered, "start": future_start, "close": 999.0}
        db.execute(
            "INSERT INTO btc_candles VALUES (?,?,?,?)",
            (
                "Coinbase future test row", future_start, json.dumps(future),
                (NOW + timedelta(seconds=1)).isoformat(),
            ),
        )

    payload = frame()
    payload["btc_candles"] = {
        "source": "Coinbase BTC-USD public one-minute candles",
        "received_at": NOW.isoformat(),
        "diagnostics": {"status": "INCOMPLETE", "missing_bars": 2},
        "candles": [
            {
                "start": stamp, "open": 100.0, "high": 102.0, "low": 99.0,
                "close": 101.0, "volume": 2.0,
            }
            for stamp in range(first, cutoff, 60)
            if stamp not in {missing, future_start}
        ],
    }

    assert monitor.accept_candle_batch(payload, NOW) is True
    history = payload["btc_candles"]
    assert len(history["candles"]) == 1439
    assert history["diagnostics"]["missing_intervals"] == [
        datetime.fromtimestamp(future_start, timezone.utc).isoformat()
    ]
    assert history["diagnostics"]["journal_recovery"]["bars"] == 1
    assert next(bar for bar in history["candles"] if bar["start"] == missing) == recovered
    assert all(bar["start"] != future_start for bar in history["candles"])

    # Once the second row's genuine receipt is within the allowed cutoff, the
    # same bounded recovery becomes complete without changing old records.
    later = NOW + timedelta(seconds=2)
    completed = journal.recover_recorded_candles(history, later)
    assert completed["diagnostics"]["status"] == "READY"
    assert completed["diagnostics"]["missing_bars"] == 0
    assert len(completed["candles"]) == 1440
    assert "error" not in completed


def test_candle_persistence_failure_keeps_live_chart_and_reports_error(tmp_path, monkeypatch):
    """A full disk must not kill the collector or erase its verified preload."""
    journal = Journal(tmp_path / "j.db")
    monitor = Monitor(None, journal)
    payload = frame()
    payload["btc_candles"] = {
        "source": "Coinbase BTC-USD public one-minute candles",
        "received_at": NOW.isoformat(),
        "diagnostics": {"status": "READY", "missing_bars": 0},
        "candles": [{
            "start": int(NOW.timestamp()) - 60,
            "open": 100.0, "high": 102.0, "low": 99.0,
            "close": 101.0, "volume": 2.0,
        }],
    }

    def disk_full(*_args, **_kwargs):
        raise OSError("simulated disk pressure")

    monkeypatch.setattr(journal, "record_candles", disk_full)
    assert monitor.accept_candle_batch(payload, NOW) is False
    assert monitor.latest_candles is payload["btc_candles"]
    assert monitor.runtime_meter.failures()["candle_persistence"]["error_type"] == "OSError"

    chart = journal.signal_chart(
        60, limit=30, candle_fallback=monitor.latest_candles
    )
    assert chart["status"] == "READY"
    assert chart["fallback_kind"] == "LIVE_VERIFIED_PRELOAD"
    assert len(chart["bars"]) == 1


def test_opening_sqlite_lock_is_reported_as_wait_without_resetting_live_state(
    tmp_path, monkeypatch
):
    journal = Journal(tmp_path / "locked.db")
    monitor = Monitor(None, journal)
    payload = frame()

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(journal, "opening_record", locked)
    monitor.tick((payload, NOW, NOW, 1.0))

    initial = monitor.state["prediction_engine"]["initial"]
    assert initial["direction"] == "WAIT"
    assert initial["up"] is None
    assert initial["status"] == "UNAVAILABLE"
    assert initial["reason"].startswith("OPENING_STORAGE_UNAVAILABLE")
    assert monitor.state.get("connection_error") is not True
    assert monitor.runtime_meter.failures()["opening_storage"]["error_type"] == (
        "OperationalError"
    )


def test_storage_health_reports_root_pressure_without_scanning_database(
    tmp_path, monkeypatch
):
    journal = Journal(tmp_path / "health.db")
    usage = __import__("collections").namedtuple("usage", "total used free")
    monkeypatch.setattr(
        "src.signals_display.monitor.shutil.disk_usage",
        lambda _path: usage(100 * 1024**3, 93 * 1024**3, 7 * 1024**3),
    )

    health = journal.storage_health()
    assert health["status"] == "CRITICAL_DISK_PRESSURE"
    assert health["filesystem_used_percent"] == 93.0
    assert health["filesystem_free_bytes"] == 7 * 1024**3


def test_candle_integrity_endpoint_reports_full_window_and_exact_gap(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("src.signals_display.server.utcnow", lambda: NOW)
    cutoff = int(NOW.timestamp()) // 60 * 60
    monitor = Monitor(None, Journal(tmp_path / "integrity.db"))
    monitor.latest_candles = {
        "source": "Coinbase verified test preload", "received_at": NOW.isoformat(),
        "diagnostics": {"status": "READY"},
        "candles": [
            {"start": stamp, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
            for stamp in range(cutoff - 86400, cutoff, 60)
        ],
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(monitor))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/candle-integrity"
        with urlopen(url, timeout=2) as response:
            complete = json.load(response)
        assert complete["status"] == "READY"
        assert complete["bars"] == complete["unique_bars"] == 1440
        assert complete["starts"] == list(range(cutoff - 86400, cutoff, 60))

        missing = cutoff - 300
        monitor.latest_candles["candles"] = [
            bar for bar in monitor.latest_candles["candles"] if bar["start"] != missing
        ]
        monitor.latest_candles["diagnostics"].update(
            provider_attempts=[{"provider": "Coinbase Exchange candles", "status": "UNAVAILABLE"}],
            provider_backoffs=[{"endpoint": "https://example.invalid", "retry_after_seconds": 12}],
            next_retry_at="2026-10-26T12:16:12+00:00",
            reason="provider retry pending",
        )
        with urlopen(url, timeout=2) as response:
            incomplete = json.load(response)
        assert incomplete["status"] == "INCOMPLETE"
        assert incomplete["missing_intervals"] == [missing]
        assert incomplete["recovery"]["next_retry_at"] == "2026-10-26T12:16:12+00:00"
        assert incomplete["recovery"]["attempts"][0]["status"] == "UNAVAILABLE"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_prediction_enrichment_failure_isolated_and_next_frame_runs(tmp_path):
    monitor = Monitor(None, Journal(tmp_path / "j.db"))

    class Feed:
        fail = True

        def enriched(self, payload, _now):
            if self.fail:
                raise ValueError("malformed optional stream frame")
            return payload

    feed = Feed()
    collected = (frame(), NOW, NOW, 1.0)
    failure = process_prediction_frame(monitor, feed, collected)
    assert isinstance(failure, ValueError)
    assert monitor.runtime_meter.failures()["prediction"]["error_type"] == "ValueError"

    feed.fail = False
    assert process_prediction_frame(monitor, feed, collected) is None
    assert monitor.state_version == 1


def test_history_pages_are_indexed_bounded_and_do_not_run_research(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "j.db")
    with journal.connect() as db:
        db.executemany(
            "INSERT INTO predictions(mode,ticker,timestamp,payload) VALUES (?,?,?,?)",
            [
                ("REPLAY / SIMULATED", "KXBTC15M-MOCK", str(i), '{"unneeded":"blob"}')
                for i in range(5000)
            ],
        )
    monkeypatch.setattr(journal, "performance", lambda: pytest.fail("Research on history page"))
    one = journal.history_page(limit=20)
    two = journal.history_page(before_id=one["pagination"]["next_before_id"], limit=20)
    assert len(one["predictions"]) == len(two["predictions"]) == 20
    assert one["predictions"][0]["id"] == 5000
    assert two["predictions"][0]["id"] == 4980
    assert not {r["id"] for r in one["predictions"]} & {r["id"] for r in two["predictions"]}
    with journal.read() as db:
        plan = " ".join(
            str(tuple(r))
            for r in db.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM predictions WHERE id<? ORDER BY id DESC LIMIT ?",
                (5000, 20),
            )
        )
        assert "SEARCH" in plan and "INTEGER PRIMARY KEY" in plan
        assert db.execute("SELECT COUNT(*) FROM predictions").fetchone()[0] == 5000


def test_fast_main_state_and_pagination_during_blocked_research(tmp_path):
    monitor = Monitor(None, Journal(tmp_path / "j.db"))
    monitor.state = analyze(frame(), NOW)
    monitor.state_version = 1
    monitor.state["model"] = {
        "version": "test",
        "coverage": {"raw": "x" * 150000},
        "developing_candle": {
            "status": "DEVELOPING", "start": 1, "open": 2,
            "high": 3, "low": 1, "close": 2.5,
        },
    }
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        assert release.wait(5)
        return {"validated": False}

    monitor.research_report.calculate = slow
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(monitor))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def get(path):
        with urlopen(base + path, timeout=2) as response:
            return json.load(response)

    try:
        assert get("/api/research")["status"] == "CALCULATING"
        assert started.wait(2)
        timer = perf_counter()
        data = get("/api/state?view=main")
        assert perf_counter() - timer < 1
        assert "coverage" not in data["model"] and data["market"]
        assert data["model"]["developing_candle"]["status"] == "DEVELOPING"
        assert "connection_diagnostics" not in data and "streaming" not in data
        assert "blockers" not in data["scalping_monitor"]
        assert "checks" not in data["scalping_monitor"]
        assert len(json.dumps(data)) < 30000
        assert get("/api/history-page?limit=20")["pagination"]["limit"] == 20
        assert len(json.dumps(get("/api/state?view=details"))) > 150000
        version = get("/api/state-version?after=0&timeout=1")
        assert version["changed"] is True
        assert version["state_version"] == monitor.state_version
        for path in ("/api/history-page?limit=101", "/api/history-page?before_id=-1"):
            with pytest.raises(HTTPError) as error:
                get(path)
            assert error.value.code == 400
        with pytest.raises(HTTPError) as error:
            get("/api/account-history")
        assert error.value.code == 403  # Public mode never exposes a saved private account.
    finally:
        release.set()
        monitor.research_report.close()
        monitor.engine_report.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_indexed_settlement_queue_migrates_without_altering_predictions(tmp_path):
    journal = Journal(tmp_path / "j.db")
    before = analyze(frame(), NOW)
    # A legacy record, predating the queue migration.
    with journal.connect() as db:
        db.execute(
            "INSERT INTO predictions(mode,ticker,timestamp,payload) VALUES (?,?,?,?)",
            ("PUBLIC MARKET DATA", before["market"]["ticker"], NOW.isoformat(), json.dumps(before)),
        )
    journal.seed_settlement_queue()
    assert journal.due_settlements(NOW) == []
    assert journal.due_settlements(NOW + timedelta(minutes=11)) == [before["market"]["ticker"]]
    journal.settle(before["market"]["ticker"], "yes", "PUBLIC MARKET DATA")
    assert journal.due_settlements(NOW + timedelta(minutes=11)) == []
    journal.seed_settlement_queue()
    with journal.read() as db:
        row = db.execute("SELECT payload,settlement_up FROM predictions").fetchone()
        assert json.loads(row[0]) == before and row[1] == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_raw_feed_is_archived_once_without_bloating_new_prediction_rows(tmp_path):
    journal = Journal(tmp_path / "j.db")
    state = analyze(frame(), NOW)
    raw = {"status": "CONNECTED", "data": {"observed_at": NOW.isoformat(), "book": "x" * 100000}}
    state["model"] = {"coverage": {"Mock venue": raw}, "version": "experimental"}
    journal.record_feeds(state["model"]["coverage"])
    journal.step(state)
    with journal.read() as db:
        stored = db.execute("SELECT payload FROM predictions").fetchone()[0]
        assert len(stored) < 30000
        ref = json.loads(stored)["model"]["coverage"]["Mock venue"]["raw_observation"]
        recovered = db.execute(
            "SELECT payload FROM feed_observations WHERE source=? AND timestamp=?",
            (ref["source"], ref["timestamp"]),
        ).fetchone()[0]
        assert json.loads(recovered) == raw
    assert state["model"]["coverage"]["Mock venue"] == raw  # Live view unchanged.


def test_prediction_evidence_is_bounded_even_when_live_diagnostics_are_large(tmp_path):
    journal = Journal(tmp_path / "j.db")
    state = analyze(frame(), NOW)
    state["model"] = {
        "version": "bounded-test",
        "candidate_features": {"values": {"return_1m": 0.01}},
        "coverage": {"large": {"status": "LIVE", "debug": "x" * 2_000_000}},
    }
    journal.step(state)
    with journal.read() as db:
        raw = db.execute("SELECT payload FROM predictions").fetchone()[0]
    saved = json.loads(raw)
    assert len(raw) < 65536
    assert saved["schema"] == "compact-prediction-evidence-v1"
    assert saved["model"]["candidate_features"]["values"]["return_1m"] == 0.01
    assert "debug" not in raw


def test_stored_candidate_values_omit_nulls_and_readers_see_identical_features(tmp_path):
    from src.signals_display import learning
    from src.signals_display.features import FEATURES

    journal = Journal(tmp_path / "j.db")
    state = analyze(frame(), NOW)
    values = {name: None for name in FEATURES} | {"return_1m": 0.01, "distance_scaled": 0.0}
    state["model"] = {"version": "null-omit-test", "candidate_features": {"values": dict(values)}}
    journal.step(state)
    with journal.read() as db:
        raw = db.execute("SELECT payload FROM predictions").fetchone()[0]
        kinds = db.execute(
            "SELECT json_type(payload,'$.model.candidate_features.values.return_1m'),"
            "json_type(payload,'$.model.candidate_features.values.return_3m') FROM predictions"
        ).fetchone()
    saved = json.loads(raw)["model"]["candidate_features"]
    assert saved["values"] == {"return_1m": 0.01, "distance_scaled": 0.0}  # zero is kept, only None dropped
    assert saved["null_values_omitted"] is True and tuple(kinds) == ("real", None)
    assert state["model"]["candidate_features"]["values"] == values       # live state untouched
    prep = {"names": ["return_1m", "return_3m", "distance_scaled"], "means": [0.0, 0.0, 0.1],
            "scales": [1.0, 1.0, 1.0]}
    assert learning.transform(saved["values"], prep) == learning.transform(values, prep)


def test_quick_learning_summary_uses_compact_records(tmp_path):
    journal = Journal(tmp_path / "signals.db")
    with journal.connect() as db:
        db.execute(
            "INSERT INTO btc_engine_contracts VALUES (?,?,?,?,?)",
            ("PUBLIC MARKET DATA", "KXBTC15M-FAST", "2026-10-30T20:15:00+00:00", 12,
             "2026-10-30T20:14:00+00:00"),
        )
        db.execute(
            "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
            ("KXBTC15M-FAST", "official", "2026-10-30T20:16:00+00:00", 1),
        )
        db.execute(
            "INSERT INTO btc_engine_opening VALUES (?,?,?,?,?,?,?,?)",
            ("PUBLIC MARKET DATA", "KXBTC15M-FAST", "2026-10-30T20:00:01+00:00",
             "2026-10-30T20:00:00+00:00", "2026-10-30T20:15:00+00:00", .7,
             "DELAYED", "{}"),
        )
    value = journal.quick_learning_summary()
    assert value["recorded_markets"] == 1
    assert value["timestamped_prediction_revisions"] == 12
    assert value["official_settlements"] == 1
    assert value["correct_directional_openings"] == 1
    assert value["opening_directional_accuracy"] == 1
    assert value["current_policy"] == {
        "cohort": "verified-opening-policy-v2",
        "settled_openings": 0,
        "directional_opening_calls": 0,
        "correct_directional_openings": 0,
        "incorrect_directional_openings": 0,
        "wait_openings": 0,
        "directional_accuracy": None,
        "accuracy_interval": None,
        "directional_coverage": None,
        "historical_rows_rewritten": False,
    }


def test_new_opening_score_cohort_starts_without_rewriting_lifetime_history(tmp_path):
    journal = Journal(tmp_path / "signals.db")
    payload = json.dumps(
        {
            "up": 0.7,
            "direction": "UNCLEAR",
            "score_cohort": "verified-opening-policy-v2",
            "model": "opening24h-zero-drift-final-average-v1",
        }
    )
    with journal.connect() as db:
        db.execute(
            "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
            ("KXBTC15M-NEW", "official", "2026-10-30T20:16:00+00:00", 1),
        )
        db.execute(
            "INSERT INTO btc_engine_opening VALUES (?,?,?,?,?,?,?,?)",
            (
                "PUBLIC MARKET DATA",
                "KXBTC15M-NEW",
                "2026-10-30T20:00:01+00:00",
                "2026-10-30T20:00:00+00:00",
                "2026-10-30T20:15:00+00:00",
                0.7,
                "DELAYED",
                payload,
            ),
        )
    value = journal.quick_learning_summary()
    assert value["current_policy"]["settled_openings"] == 1
    assert value["current_policy"]["directional_opening_calls"] == 0
    assert value["current_policy"]["wait_openings"] == 1
    assert value["current_policy"]["directional_accuracy"] is None
    assert value["settled_opening_probability_samples"] == 1


def test_storage_health_is_constant_time_and_preserves_database(tmp_path):
    journal = Journal(tmp_path / "j.db")
    before = Path(journal.path).stat().st_size
    health = journal.storage_health()
    assert health["database_bytes"] == before
    assert health["status"] == "NORMAL"
    assert Path(journal.path).exists()


def test_new_official_settlement_invalidates_learning_count_immediately():
    class JournalStub:
        def backfill_contract_summaries(self, limit): assert limit == 20
        def backfill_contract_reviews(self, limit): assert limit == 20
        def seed_settlement_queue(self): pass
        def due_settlements(self, _now): return ["KXBTC15M-MOCK"]
        def mark_settlement_attempt(self, _ticker, _now): pass
        def settle(self, _ticker, outcome, mode):
            assert outcome == "yes" and mode == "PUBLIC MARKET DATA"
            return True

    class FeedStub:
        def resolved(self, _ticker): return "yes"

    class ReportStub:
        def __init__(self): self.invalidated = False
        def invalidate(self): self.invalidated = True

    monitor = Monitor.__new__(Monitor)
    monitor.journal, monitor.feed = JournalStub(), FeedStub()
    monitor.engine_report = ReportStub()
    monitor.research_report = ReportStub()
    monitor.edge_report = ReportStub()
    monitor.scheduled_learning = None
    monitor.scheduled_scalp_learning = None
    monitor.readiness_at = NOW
    monitor.maintenance_error = "Official settlement result pending or inaccessible"
    monitor.maintain_settlements(NOW)
    assert monitor.readiness_at is None
    assert monitor.maintenance_error is None
    assert monitor.engine_report.invalidated
