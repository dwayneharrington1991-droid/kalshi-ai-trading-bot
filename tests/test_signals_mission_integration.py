"""Integration checks for streaming, incremental history and read-only comparisons."""
from copy import deepcopy
from datetime import timedelta
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from src.signals_display.account_readonly import ReadOnlyKalshi, AccountReadError
from src.signals_display.alerts import MonitoringAlerts, risk_alerts
from src.signals_display.comparison import model_market
from src.signals_display.monitor import PublicFeed, analyze
from src.signals_display.streaming import StreamHub
from tests.test_signals_display import NOW
from tests.test_signals_monitor import frame


def test_candle_preload_then_only_missing_minutes_are_requested(monkeypatch):
    from src.signals_display import monitor as module

    clock = [NOW]
    calls = []

    def get(url, **_kwargs):
        query = parse_qs(urlsplit(url).query)
        left, right = int(query["start"][0]), int(query["end"][0])
        calls.append((left, right))
        bars = [
            dict(
                start=str(t), open="100000", high="100002", low="99999", close="100001", volume="1"
            )
            for t in range(left, right, 60)
        ]
        return httpx.Response(200, json={"candles": bars}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: clock[0])
    feed = PublicFeed(get)
    first = feed.candles(clock[0])
    assert len(calls) == 5 and len(first["candles"]) == 1440
    old = deepcopy(first)
    clock[0] += timedelta(seconds=60)
    second = feed.candles(clock[0])
    assert len(calls) == 6 and calls[-1][1] - calls[-1][0] <= 180
    assert len(second["candles"]) == 1440 and second["refresh"]["requests"] == 1
    assert first == old  # No mutation of an earlier frozen history object.
    assert second["candles"][-1]["start"] != first["candles"][-1]["start"]


def test_overlapping_provider_revision_does_not_discard_complete_candle_window(monkeypatch):
    from src.signals_display import monitor as module

    clock = [NOW]
    calls = [0]

    def get(url, **_kwargs):
        query = parse_qs(urlsplit(url).query)
        left, right = int(query["start"][0]), int(query["end"][0])
        calls[0] += 1
        bars = []
        for stamp in range(left, right, 60):
            # After the initial preload, revise overlapping boundary bars.
            close = "100009" if calls[0] > 5 and stamp < int(clock[0].timestamp()) // 60 * 60 - 60 else "100001"
            bars.append(
                dict(start=str(stamp), open="100000", high="100010", low="99999", close=close, volume="1")
            )
        return httpx.Response(200, json={"candles": bars}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: clock[0])
    feed = PublicFeed(get)
    first = feed.candles(clock[0])
    clock[0] += timedelta(minutes=1)
    second = feed.candles(clock[0])

    assert len(second["candles"]) == 1440
    assert second["diagnostics"]["status"] == "READY"
    assert second["diagnostics"]["missing_bars"] == 0
    assert second["diagnostics"]["conflicting_duplicate_intervals"] >= 1
    assert second.get("error") is None
    # Existing accepted history is immutable; only the new minute is appended.
    first_by_start = {bar["start"]: bar for bar in first["candles"]}
    second_by_start = {bar["start"]: bar for bar in second["candles"]}
    overlap = set(first_by_start) & set(second_by_start)
    assert all(first_by_start[start] == second_by_start[start] for start in overlap)


def test_missing_coinbase_minutes_are_gap_filled_without_interpolation(monkeypatch):
    from src.signals_display import monitor as module

    cutoff = int(NOW.timestamp()) // 60 * 60
    missing = {cutoff - 300, cutoff - 120}
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        query = parse_qs(urlsplit(url).query)
        if "api.exchange.coinbase.com" in url:
            left = int(__import__("datetime").datetime.fromisoformat(query["start"][0]).timestamp())
            right = int(__import__("datetime").datetime.fromisoformat(query["end"][0]).timestamp())
            rows = [
                [t, "99999", "100002", "100000", "100001", "1"]
                for t in range(left, right, 60) if t in missing
            ]
            return httpx.Response(200, json=rows, request=httpx.Request("GET", url))
        left, right = int(query["start"][0]), int(query["end"][0])
        bars = [
            dict(start=str(t), open="100000", high="100002", low="99999",
                 close="100001", volume="1")
            for t in range(left, right, 60) if t not in missing
        ]
        return httpx.Response(200, json={"candles": bars}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    feed = PublicFeed(get)
    result = feed.candles(NOW)
    starts = [bar["start"] for bar in result["candles"]]
    assert len(starts) == 1440 and len(set(starts)) == 1440
    assert starts == list(range(cutoff - 86400, cutoff, 60))
    assert result["diagnostics"]["status"] == "READY"
    assert result["diagnostics"]["missing_bars"] == 0
    assert result["diagnostics"]["source_counts"][
        "Coinbase Exchange BTC-USD one-minute gap fill"
    ] == 2
    assert any("api.exchange.coinbase.com" in url for url in calls)


def test_primary_provider_backoff_does_not_block_independent_candle_fallback(monkeypatch):
    """A 429/backoff on brokerage history must not abort Exchange recovery."""
    from src.signals_display import monitor as module

    cutoff = int(NOW.timestamp()) // 60 * 60
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        query = parse_qs(urlsplit(url).query)
        if "api.exchange.coinbase.com" in url:
            left = int(__import__("datetime").datetime.fromisoformat(query["start"][0]).timestamp())
            right = int(__import__("datetime").datetime.fromisoformat(query["end"][0]).timestamp())
            rows = [
                [t, "99", "102", "100", "101", "1"]
                for t in range(left, right, 60)
            ]
            return httpx.Response(200, json=rows, request=httpx.Request("GET", url))
        return httpx.Response(
            429, headers={"Retry-After": "30"}, json={},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    feed = PublicFeed(get)
    result = feed.candles(NOW)

    assert result["diagnostics"]["status"] == "READY"
    assert len(result["candles"]) == 1440
    assert [bar["start"] for bar in result["candles"]] == list(
        range(cutoff - 86400, cutoff, 60)
    )
    attempts = result["diagnostics"]["provider_attempts"]
    assert attempts[0]["provider"] == "Coinbase Advanced Trade candles"
    assert attempts[0]["status"] == "UNAVAILABLE"
    assert any(
        item["provider"] == "Coinbase Exchange candles" and item["status"] == "OK"
        for item in attempts
    )
    assert result["diagnostics"]["provider_backoffs"][0]["root_failure"] == "HTTP_STATUS_429"
    assert result["diagnostics"]["next_retry_at"] is not None


def test_all_provider_backoffs_report_retry_without_freezing_rolling_window(monkeypatch):
    from src.signals_display import monitor as module

    clock = [100.0]

    def unavailable(url, **_kwargs):
        return httpx.Response(
            429, headers={"Retry-After": "20"}, json={},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    feed = PublicFeed(unavailable)
    first = feed.candles(NOW)
    assert first["diagnostics"]["status"] == "INCOMPLETE"
    assert first["diagnostics"]["missing_intervals"][0].endswith("+00:00")
    assert first["diagnostics"]["next_retry_at"] is not None
    assert len(first["diagnostics"]["provider_backoffs"]) == 3

    # Five seconds later the cache window advances even while all endpoints
    # remain inside their independent provider cooldowns.
    clock[0] += 5
    later = NOW + timedelta(minutes=1)
    second = feed.candles(later)
    assert second["diagnostics"]["last_attempt_at"] == later.isoformat()
    assert second["diagnostics"]["status"] == "INCOMPLETE"
    assert second["diagnostics"]["next_retry_at"] is not None


def test_shared_candle_gap_recovers_only_from_exact_timestamped_market_trades(monkeypatch):
    from src.signals_display import monitor as module

    cutoff = int(NOW.timestamp()) // 60 * 60
    absent = cutoff - 300
    trade_request = {}

    def get(url, **kwargs):
        query = parse_qs(urlsplit(url).query)
        if url.startswith(module.COINBASE_MARKET_TRADES):
            trade_request.update(query=query, timeout=kwargs.get("timeout"))
            # Unix-second strings: the live endpoint answers RFC3339 with HTTP 500.
            assert query["start"] == [str(absent)]
            assert query["end"] == [str(absent + 60)]
            return httpx.Response(200, json={"trades": [
                {"trade_id": "three", "time": __import__("datetime").datetime.fromtimestamp(absent + 50, __import__("datetime").timezone.utc).isoformat(), "price": "101", "size": "0.3"},
                {"trade_id": "one", "time": __import__("datetime").datetime.fromtimestamp(absent + 5, __import__("datetime").timezone.utc).isoformat(), "price": "100", "size": "0.1"},
                {"trade_id": "two", "time": __import__("datetime").datetime.fromtimestamp(absent + 30, __import__("datetime").timezone.utc).isoformat(), "price": "99", "size": "0.2"},
            ]}, request=httpx.Request("GET", url))
        if "api.exchange.coinbase.com" in url:
            return httpx.Response(200, json=[], request=httpx.Request("GET", url))
        left, right = int(query["start"][0]), int(query["end"][0])
        return httpx.Response(200, json={"candles": [
            dict(start=str(t), open="100", high="102", low="99", close="101", volume="1")
            for t in range(left, right, 60) if t != absent
        ]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    result = PublicFeed(get).candles(NOW)
    recovered = next(bar for bar in result["candles"] if bar["start"] == absent)
    assert (recovered["open"], recovered["high"], recovered["low"], recovered["close"]) == (
        100.0, 101.0, 99.0, 101.0
    )
    assert recovered["volume"] == pytest.approx(0.6)
    assert "market trades" in recovered["source"]
    assert result["diagnostics"]["status"] == "READY"
    assert result["diagnostics"]["trade_recovery"] == [{
        "start": absent,
        "status": "RECOVERED_FROM_VERIFIED_TRADES",
        "trades": 3,
    }]
    assert trade_request["timeout"] == 10


def test_market_trade_history_failure_remains_explicit_and_fail_closed(monkeypatch):
    from src.signals_display import monitor as module

    cutoff = int(NOW.timestamp()) // 60 * 60
    absent = cutoff - 300

    def get(url, **_kwargs):
        query = parse_qs(urlsplit(url).query)
        if url.startswith(module.COINBASE_MARKET_TRADES):
            raise httpx.ReadTimeout("historical REST timed out")
        if "api.exchange.coinbase.com" in url:
            return httpx.Response(200, json=[], request=httpx.Request("GET", url))
        left, right = int(query["start"][0]), int(query["end"][0])
        return httpx.Response(200, json={"candles": [
            dict(start=str(t), open="100", high="102", low="99", close="101", volume="1")
            for t in range(left, right, 60) if t != absent
        ]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    result = PublicFeed(get).candles(NOW)

    assert result["diagnostics"]["status"] == "INCOMPLETE"
    assert result["diagnostics"]["missing_intervals"] == [
        __import__("datetime").datetime.fromtimestamp(
            absent, __import__("datetime").timezone.utc
        ).isoformat()
    ]
    assert result["diagnostics"]["trade_recovery"] == [{
        "start": absent,
        "status": "UNAVAILABLE",
        "reason": "ReadTimeout: historical REST timed out",
    }]
    assert "MISSING_CANDLES" in result["error"]


@pytest.mark.parametrize("trades", [
    [
        {"trade_id": "duplicate", "time": NOW.isoformat(), "price": "100", "size": "1"},
        {"trade_id": "duplicate", "time": NOW.isoformat(), "price": "100", "size": "1"},
    ],
    [
        {"trade_id": "future", "time": (NOW + timedelta(minutes=2)).isoformat(), "price": "100", "size": "1"},
    ],
])
def test_trade_recovery_rejects_duplicate_or_out_of_window_receipts(trades):
    start = int(NOW.timestamp()) // 60 * 60

    def get(url, **_kwargs):
        return httpx.Response(200, json={"trades": trades}, request=httpx.Request("GET", url))

    with pytest.raises(ValueError):
        PublicFeed(get)._candle_from_market_trades(start, start + 60)


def test_unrecoverable_candle_gap_is_explicitly_incomplete(monkeypatch):
    from src.signals_display import monitor as module

    cutoff = int(NOW.timestamp()) // 60 * 60
    absent = cutoff - 120

    def get(url, **_kwargs):
        query = parse_qs(urlsplit(url).query)
        if "api.exchange.coinbase.com" in url:
            return httpx.Response(200, json=[], request=httpx.Request("GET", url))
        left, right = int(query["start"][0]), int(query["end"][0])
        bars = [
            dict(start=str(t), open="100000", high="100002", low="99999",
                 close="100001", volume="1")
            for t in range(left, right, 60) if t != absent
        ]
        return httpx.Response(200, json={"candles": bars}, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "utcnow", lambda: NOW)
    result = PublicFeed(get).candles(NOW)
    assert result["diagnostics"]["status"] == "INCOMPLETE"
    assert result["diagnostics"]["missing_bars"] == 1
    assert result["error"] == "MISSING_CANDLES: 1/1440 UTC intervals unavailable after backfill"


def test_provider_retry_after_prevents_extra_requests(monkeypatch):
    from src.signals_display import monitor as module

    clock, calls = [10.0], []

    def get(url, **_kwargs):
        calls.append(url)
        return httpx.Response(
            429, headers={"Retry-After": "10"}, json={}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    feed = PublicFeed(get)
    url = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
    with pytest.raises(httpx.HTTPStatusError):
        feed._read(url)
    with pytest.raises(ValueError, match="BACKOFF"):
        try:
            feed._read(url)
        except ValueError as exc:
            assert feed.poll_failure_code(exc) == "HTTP_STATUS_429"
            raise
    assert len(calls) == 1
    clock[0] = 20.1
    with pytest.raises(httpx.HTTPStatusError):
        feed._read(url)
    assert len(calls) == 2


def test_public_poll_value_error_reports_stage_and_actual_safe_cause():
    feed = PublicFeed(lambda *_args, **_kwargs: None, multi_venue=False)
    feed.poll_stage = "KALSHI_MARKET_VALIDATION"
    assert feed.poll_failure_code(ValueError("Repeated public pagination cursor")) == (
        "PUBLIC_KALSHI_MARKET_VALIDATION_Repeated_public_pagination_cursor"
    )


def test_stream_merge_preserves_receipts_and_never_refreshes_old_book():
    feed = PublicFeed(lambda *_args, **_kwargs: None)
    stream = StreamHub(autostart=False)
    feed.streams = stream
    message = {
        "channel": "ticker",
        "sequence_num": 0,
        "timestamp": NOW.isoformat(),
        "events": [
            {
                "type": "update",
                "tickers": [
                    {
                        "product_id": "BTC-USD",
                        "price": "100025",
                        "best_bid": "100024",
                        "best_ask": "100026",
                    }
                ],
            }
        ],
    }
    stream.process_coinbase(message, received_at=NOW, received_monotonic=10)
    original = frame()
    merged = feed.enriched(original, NOW + timedelta(milliseconds=500))
    assert merged["reference"]["price"] == 100025
    assert merged["reference"]["observed_at"] == NOW.isoformat()
    assert merged["markets"][0]["observed_at"] == original["markets"][0]["observed_at"]
    assert merged["stream_observations"] and stream.drain_observations() == []
    late = feed.enriched(original, NOW + timedelta(seconds=6))
    assert late["reference"] == original["reference"]
    assert analyze(late, NOW + timedelta(seconds=6))["stale"]
    assert original["reference"]["price"] == 100020
    stream.close()


def test_market_stream_handshake_is_fixed_get_and_permission_gated():
    signed = []
    client = ReadOnlyKalshi("MOCK_ONLY", lambda text: signed.append(text) or "MOCK_SIGNATURE")
    client.permissions = lambda: {"read_only_verified": False}
    with pytest.raises(AccountReadError, match="permissions"):
        client.websocket_headers()
    assert not signed
    client.permissions = lambda: {"read_only_verified": True}
    headers = client.websocket_headers()
    assert set(headers) == {
        "KALSHI-ACCESS-KEY",
        "KALSHI-ACCESS-TIMESTAMP",
        "KALSHI-ACCESS-SIGNATURE",
    }
    assert signed == [headers["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/ws/v2"]
    with pytest.raises(TypeError):
        client.websocket_headers("/trade-api/v2/portfolio/orders")
    for method in ("POST", "DELETE", "PATCH", "PUT"):
        with pytest.raises(AccountReadError):
            client.request(method, "/trade-api/v2/portfolio/orders")
    assert len(signed) == 1


def test_fresh_book_cannot_keep_stale_btc_forecast_live(tmp_path):
    from src.signals_display.monitor import Journal
    from src.signals_display.server import Monitor

    monitor = Monitor(None, Journal(tmp_path / "j.db"))
    state = analyze(frame(), NOW)
    state["reference"]["observed_at"] = (NOW - timedelta(seconds=6)).isoformat()
    state["prediction_engine"] = {
        "status": "EXPERIMENTAL",
        "up": 0.8,
        "down": 0.2,
        "initial": {"up": 0.6, "generated_at": NOW.isoformat()},
    }
    monitor.state = state
    result = monitor.snapshot()
    assert result["market_health"]["contract_quotes_fresh"]
    assert not result["market_health"]["reference_fresh"]
    assert result["stale"] and result["prediction_engine"]["up"] == 0.8
    assert result["prediction_engine"]["status"] == "STALE_LAST_KNOWN"
    assert result["trade_decision"]["action"] == "WAIT"
    assert result["prediction_engine"]["initial"]["up"] == 0.6


def test_positive_theoretical_value_never_becomes_validated_trade_edge():
    state = analyze(frame(), NOW)
    state["prediction_engine"] = {"status": "EXPERIMENTAL", "up": 0.8, "down": 0.2}
    result = model_market(state, slippage=0.01)
    assert result["status"] == "EDGE UNVERIFIED" and not result["actionable"]
    up = result["sides"]["up"]
    assert up["net_ev"] == pytest.approx(0.8 - 0.53 - up["entry_fee"])
    state["market"]["quotes"]["up"]["ask_size"] = 0
    assert model_market(state)["sides"]["up"]["net_ev"] is None
    state["stale"] = True
    assert model_market(state)["sides"]["down"]["model_probability"] is None


def test_advisory_alerts_deduplicate_and_risk_requires_explicit_limits():
    alerts = MonitoringAlerts()
    state = analyze(frame(), NOW)
    state["remaining_seconds"] = 59
    assert len(alerts.update(state)) == len(alerts.update(state)) == 1
    events = alerts.update(
        {**state, "stale": True, "now": (NOW + timedelta(seconds=1)).isoformat()}
    )
    assert len(events) == 2 and events[-1]["type"] == "DATA_OUTAGE"
    account = {
        "status": "READ_ONLY_CONNECTED",
        "holdings": [{"status": "OPEN", "ticker": "KXBTC15M-MOCK", "quantity": 10}],
    }
    assert risk_alerts(account, NOW) == []
    account["limits"] = {
        "max_account_quantity": 5,
        "max_per_contract_quantity": 3,
        "minimum_cash_reserve": 1,
    }
    events = risk_alerts(account, NOW)
    assert len(events) == 2 and len({e["id"] for e in events}) == 2
    assert account["holdings"][0]["quantity"] == 10
    account["status"] = "ACCOUNT_STALE"
    assert risk_alerts(account, NOW) == []


def test_scheduled_model_work_is_archive_only_and_not_repeated(tmp_path):
    from src.signals_display.monitor import Journal
    from src.signals_display.model_registry import scheduled_evaluation, ModelRegistry

    journal = Journal(tmp_path / "public.db")
    with journal.connect() as db:
        db.executemany(
            "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
            [(f"KXBTC15M-{i}", "official", NOW.isoformat(), i % 2) for i in range(80)],
        )
    directory = tmp_path / "registry"
    report = scheduled_evaluation(journal.path, directory, NOW)
    assert report["status"] == "INSUFFICIENT_OFFICIAL_LABELS" and report["official_contracts"] == 80
    assert not report["active_model_changed"] and report["archived_version"] is None
    assert ModelRegistry(directory).state()["active_version"] is None
    assert (
        scheduled_evaluation(journal.path, directory, NOW + timedelta(hours=1))["status"]
        == "MODEL_UPDATE_NOT_DUE"
    )
    with journal.read() as db:
        assert db.execute("SELECT COUNT(*) FROM forecast_outcomes").fetchone()[0] == 80


def test_running_pipeline_processes_streams_between_rest_polls_and_rolls_over(
    tmp_path, monkeypatch
):
    """Publish fresh stream receipts twice before the REST update can complete."""
    from datetime import datetime, timezone
    from http.server import ThreadingHTTPServer
    from queue import Queue
    import signal
    import sys
    import threading
    from urllib.request import ProxyHandler, build_opener
    from src.signals_display import server as module
    from tests.test_signals_prediction_engine import history

    started = datetime.now(timezone.utc)
    boundary = started + timedelta(seconds=2)
    clock = [0.0]
    wall = [started]
    completed = Queue()
    processing = threading.local()
    rest_waiting = threading.Event()
    allow_rollover = threading.Event()
    opened = threading.Event()
    servers = []
    feeds = []
    polls = []

    # Advance the prediction worker by exactly its configured 500 ms minimum.
    # Allow a generous real timeout for CI scheduling, without ever reaching
    # the worker's one-second no-new-input fallback on the test clock.
    real_process = module.process_prediction_frame

    def process(*args):
        result = real_process(*args)
        processing.completed = True
        return result

    def monotonic_fixture():
        value = clock[0]
        if getattr(processing, "completed", False):
            processing.completed = False
            # This read is the value assigned to last_processed by the worker.
            completed.put(value)
        return value

    class FakeFeed(PublicFeed):
        def __init__(self):
            super().__init__(get=lambda *_a, **_kw: pytest.fail("External request"), multi_venue=False)
            self.streams = StreamHub(autostart=False)
            self.candle_cache = history(started)
            feeds.append(self)

        def poll(self):
            polls.append(wall[0])
            if len(polls) > 1:
                rest_waiting.set()
                if not allow_rollover.wait(15):
                    pytest.fail("Fixture did not release the in-flight REST poll")
            now = wall[0]
            rolled = now >= boundary
            opening = boundary if rolled else boundary - timedelta(minutes=15)
            data = frame()
            data.update(clock=now.isoformat(), now=now.isoformat(), mode="PUBLIC MARKET DATA",
                        evidence={}, btc_candles=self.candle_cache)
            data["reference"]["observed_at"] = now.isoformat()
            data["markets"][0].update(
                ticker="KXBTC15M-NEW" if rolled else "KXBTC15M-OLD",
                opens_at=opening.isoformat(),
                closes_at=(opening + timedelta(minutes=15)).isoformat(),
                observed_at=now.isoformat(),
                mapping_verified=True,
                averaging_rule_verified=True,
                comparison_operator=">=",
            )
            return data

    def server_factory(*args, **kwargs):
        server = ThreadingHTTPServer(*args, **kwargs)
        servers.append(server)
        opened.set()
        return server

    monkeypatch.setattr(module, "PublicFeed", FakeFeed)
    monkeypatch.setattr(module, "ThreadingHTTPServer", server_factory)
    monkeypatch.setattr(module, "process_prediction_frame", process)
    monkeypatch.setattr(module, "monotonic", monotonic_fixture)
    monkeypatch.setattr(module, "utcnow", lambda: wall[0])
    monkeypatch.setattr(signal, "signal", lambda *_args: None)
    monkeypatch.setattr(
        sys, "argv", [
            "dashboard", "--mode", "public", "--port", "0",
            "--journal", str(tmp_path / "j.db"), "--account-store", str(tmp_path / "a.db"),
            "--processing-ms", "500", "--disable-scheduled-learning",
        ],
    )
    thread = threading.Thread(target=module.main, daemon=True)
    thread.start()
    opener = build_opener(ProxyHandler({}))  # Only the ephemeral local fixture.

    def published_state(expected_clock):
        assert completed.get(timeout=10) == expected_clock
        with opener.open(f"http://127.0.0.1:{servers[0].server_port}/api/state?view=main",
                         timeout=5) as response:
            return json.load(response)

    try:
        assert opened.wait(10)
        initial = published_state(0)
        assert initial["market"]["ticker"] == "KXBTC15M-OLD"
        assert rest_waiting.wait(10)
        collection = initial["runtime"]["collection_completed_at"]
        assert collection is not None
        previous_version = initial["runtime"]["state_version"]

        for sequence, price in enumerate((100001, 100003), start=1):
            wall[0] = started + timedelta(seconds=sequence / 2)
            receipt = wall[0].isoformat()
            feeds[0].streams.process_coinbase(
                {"channel": "ticker", "sequence_num": sequence, "timestamp": receipt,
                 "events": [{"tickers": [{"product_id": "BTC-USD", "price": str(price),
                                          "best_bid": "99999", "best_ask": "100005"}]}]},
                received_at=wall[0],
            )
            clock[0] = sequence / 2
            state = published_state(clock[0])
            assert state["market"]["ticker"] == "KXBTC15M-OLD"
            assert state["runtime"]["collection_completed_at"] == collection
            assert state["runtime"]["state_version"] == previous_version + 1
            assert state["reference"]["price"] == price
            assert state["reference"]["observed_at"] == receipt
            assert len(polls) == 2  # The second request still has no response.
            previous_version = state["runtime"]["state_version"]

        wall[0] = boundary
        clock[0] += 0.5
        allow_rollover.set()
        rolled = published_state(clock[0])
        assert rolled["market"]["ticker"] == "KXBTC15M-NEW"
        assert rolled["market"]["opens_at"] == boundary.isoformat()
        assert rolled["runtime"]["collection_completed_at"] > collection
        assert rolled["runtime"]["state_version"] == previous_version + 1
    finally:
        allow_rollover.set()
        if servers:
            servers[0].shutdown()
        thread.join(timeout=10)
    assert not thread.is_alive()
