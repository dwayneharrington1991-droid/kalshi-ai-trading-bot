"""Credential-free public GET adapter, replay engine, and simulation journal.

No trading SDK, settings, environment loading, private API, or order operations.
"""
from __future__ import annotations
from .storage import connect as storage_connect

from dataclasses import asdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import threading
import json
import math
import re
import shutil
from pathlib import Path
import sqlite3
from time import perf_counter, monotonic
from urllib.parse import urlencode, quote

import httpx

from .coverage import FeedHub
from . import prediction_engine
from . import scalp_paper
from . import edge_scanner
from . import strategy_paper
from .model import Display, evaluate, fee, number, timestamp
from .edges import assess_edges
from .reliability import metrics, wilson
from .multi_asset import asset_of, ALIASES
from .contract_rules import snapshot as contract_rule_snapshot

UTC = timezone.utc
LIVE_JOURNAL_MAINTENANCE_LIMIT_BYTES = 512 * 1024 * 1024
CONTRACT_SUMMARY_MIGRATION = "btc_engine_contract_summaries_v1"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
COINBASE = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
COINBASE_EXCHANGE_CANDLES = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
COINBASE_MARKET_TRADES = "https://api.coinbase.com/api/v3/brokerage/market/products/BTC-USD/ticker"
CANDLE_WINDOW = 1440
CANDLE_SECONDS = 60
TRADE_RECOVERY_LIMIT = 1000
TRADE_RECOVERY_MAX_MINUTES = 5
TRADE_RECOVERY_MAX_PAGES = 10  # bounded: at most 10 x 1000 trades for one minute
# A minute the trade endpoint CONFIRMED to contain no trades cannot be filled
# (no bar is ever invented). Re-check it at most this often instead of on
# every 5-second retry for up to 24 hours.
CONFIRMED_EMPTY_RECHECK_SECONDS = 600
# A feed that carries a candle history (Kraken spot: 721 one-minute bars, ~90 KB) used to store the whole
# history in every feed_observations row, ~1.5 GB/day of repeats.  Closed bars are now archived once in
# feed_candles (first receipt time kept); each row keeps only the last bars inline, because only the newest
# (still forming) bar ever changes.  expand_feed_candles() rebuilds the exact original list.
CANDLE_INLINE_TAIL = 2


def utcnow():
    return datetime.now(UTC)


class PublicFeed:
    """Only fixed public market-data GETs; never reads trading credentials."""

    def __init__(self, get=None, multi_venue=None):
        # Reuse bounded TLS connections across the one-second metadata loop and
        # background candle/discovery workers. httpx.Client is thread-safe; a
        # fresh client per request caused needless handshakes and proxy churn.
        self.client = (
            httpx.Client(
                timeout=httpx.Timeout(10, connect=4),
                follow_redirects=False,
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
            )
            if get is None
            else None
        )
        self.get = get or self.client.get
        self.transport_diagnostics = []
        self.candle_cache = None
        self.candles_checked = None
        self.confirmed_empty_minutes = {}       # minute start -> confirmation time
        self.only_confirmed_empty_missing = False
        self.candle_diagnostics = {
            "status": "WARMING_UP", "last_attempt_at": None,
            "last_success_at": None, "error_type": None,
        }
        from concurrent.futures import ThreadPoolExecutor

        self.candle_pool = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="public-candles")
            if get is None
            else None
        )
        self.candle_job = None
        self.candle_started = None
        self.multi_asset_cache = {"markets": [], "references": {}, "histories": {}}
        self.multi_series_cache = {}
        self.multi_asset_pool = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="public-multi-asset")
            if get is None else None
        )
        self.multi_asset_job = None
        self.multi_asset_started = None
        self.multi_asset_diagnostics = {
            "status": "WARMING_UP", "last_attempt_at": None,
            "last_success_at": None, "error_type": None,
            "markets_scanned": 0, "compatible_markets": 0,
        }
        self.series_cache = None
        self.series_cached_at = None
        self.book_cache = {}
        self.book_job = None
        self.book_job_ticker = None
        self.book_started = None
        self.book_pool = (
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="public-kalshi-depth")
            if get is None else None
        )
        self.kalshi_stream = None
        self.streams = None
        self.http_backoff = {}
        self.hub = (
            FeedHub(self._read, self._read_text)
            if (get is None if multi_venue is None else multi_venue)
            else None
        )
        if get is None:
            from .streaming import StreamHub

            self.streams = StreamHub(order_flow=self.hub.order_flow if self.hub else None)
        if self.candle_pool is not None:
            self.sampled_candles(utcnow())

    def close(self):
        """Release public transports/workers without touching persisted state."""
        if self.streams:
            self.streams.close()
        if self.kalshi_stream:
            self.kalshi_stream.close()
        if self.hub:
            self.hub.close()
        if self.candle_pool:
            self.candle_pool.shutdown(wait=False, cancel_futures=True)
        if self.multi_asset_pool:
            self.multi_asset_pool.shutdown(wait=False, cancel_futures=True)
        if self.book_pool:
            self.book_pool.shutdown(wait=False, cancel_futures=True)
        if self.client:
            self.client.close()

    def _read(self, url, timeout=4):
        started = perf_counter()
        diagnostic = {
            "endpoint": url.split("?")[0],
            "exchange_event_latency": "unknown; receipt timestamps only",
        }
        try:
            retry = self.http_backoff.get(diagnostic["endpoint"], {})
            if monotonic() < retry.get("until", 0):
                diagnostic["retry_after_seconds"] = round(retry["until"] - monotonic(), 2)
                diagnostic["failure_reason"] = "PUBLIC_HTTP_BACKOFF"
                diagnostic["root_failure"] = retry.get("root_failure")
                raise ValueError("PUBLIC_HTTP_BACKOFF: waiting for provider retry interval")
            response = self.get(
                url,
                timeout=timeout,
                follow_redirects=False,
                headers={"Accept": "application/json", "Cache-Control": "no-cache"},
            )
            diagnostic["http_status"] = response.status_code
            if response.status_code >= 400:
                diagnostic["failure_reason"] = "HTTP_STATUS_" + str(response.status_code)
            if response.status_code == 429 or response.status_code >= 500:
                attempts = retry.get("attempts", 0) + 1
                delay = min(60, 2 ** min(attempts, 6))
                try:
                    delay = max(delay, min(120, float(response.headers.get("Retry-After", "0"))))
                except ValueError:
                    pass
                self.http_backoff[diagnostic["endpoint"]] = {
                    "until": monotonic() + delay,
                    "attempts": attempts,
                    "root_failure": diagnostic["failure_reason"],
                }
                diagnostic["retry_after_seconds"] = delay
            from email.utils import parsedate_to_datetime

            try:
                date = parsedate_to_datetime(response.headers["Date"])
                diagnostic["server_date"] = date.isoformat()
                diagnostic["server_clock_difference_seconds"] = round(
                    (date - utcnow()).total_seconds(), 3
                )
            except (KeyError, ValueError, TypeError):
                pass
            try:
                cache_age = float(response.headers["Age"]) if "Age" in response.headers else None
                diagnostic["http_cache_age_seconds"] = (
                    cache_age if cache_age is not None and math.isfinite(cache_age) else None
                )
                if (
                    cache_age is not None
                    and cache_age > 5
                    and (url == COINBASE or "/orderbook" in url)
                ):
                    diagnostic["failure_reason"] = "STALE_HTTP_CACHE"
                    raise ValueError("STALE_HTTP_CACHE: live response Age exceeds five seconds")
            except (TypeError, OverflowError):
                pass
            response.raise_for_status()
            value = response.json()
            diagnostic["status"] = "OK"
            self.http_backoff.pop(diagnostic["endpoint"], None)
            return value
        except Exception as exc:
            diagnostic["status"] = "FAILED"
            diagnostic["error_type"] = type(exc).__name__
            failure_reason = (
                "PROXY_CONNECT_FAILED"
                if isinstance(exc, httpx.ProxyError)
                else "CONNECT_TIMEOUT"
                if isinstance(exc, httpx.ConnectTimeout)
                else "READ_TIMEOUT"
                if isinstance(exc, httpx.ReadTimeout)
                else "DNS_OR_TCP_CONNECT_FAILED"
                if isinstance(exc, httpx.ConnectError)
                else diagnostic.get("failure_reason") or "PUBLIC_RESPONSE_REJECTED"
            )
            diagnostic["failure_reason"] = failure_reason
            if isinstance(exc, httpx.TransportError):
                previous = self.http_backoff.get(diagnostic["endpoint"], {})
                attempts = previous.get("attempts", 0) + 1
                delay = min(60, 2 ** min(attempts, 6))
                self.http_backoff[diagnostic["endpoint"]] = {
                    "until": monotonic() + delay,
                    "attempts": attempts,
                    "root_failure": failure_reason,
                }
                diagnostic["retry_after_seconds"] = delay
            raise
        finally:
            diagnostic.update(
                round_trip_ms=round((perf_counter() - started) * 1000, 2),
                received_at=utcnow().isoformat(),
            )
            self.transport_diagnostics.append(diagnostic)
            self.transport_diagnostics = self.transport_diagnostics[-20:]

    def failure_summary(self):
        """Latest root transport failure, excluding intentional retry waits."""
        for item in reversed(self.transport_diagnostics):
            if item.get("status") != "FAILED":
                continue
            root = item.get("root_failure") or item.get("failure_reason")
            if root and root != "PUBLIC_HTTP_BACKOFF":
                return {
                    "endpoint": item.get("endpoint"),
                    "reason": root,
                    "error_type": item.get("error_type"),
                    "observed_at": item.get("received_at"),
                }
        return None

    def retry_status(self, urls=None):
        """Return bounded provider backoff state without making a request."""
        endpoints = {url.split("?")[0] for url in urls} if urls else None
        now_mono = monotonic()
        values = []
        for endpoint, retry in self.http_backoff.items():
            if endpoints is not None and endpoint not in endpoints:
                continue
            remaining = max(0.0, float(retry.get("until", 0)) - now_mono)
            if remaining <= 0:
                continue
            values.append({
                "endpoint": endpoint,
                "retry_after_seconds": round(remaining, 2),
                "next_retry_at": (utcnow() + timedelta(seconds=remaining)).isoformat(),
                "attempts": int(retry.get("attempts", 0)),
                "root_failure": retry.get("root_failure"),
            })
        return sorted(values, key=lambda item: (item["next_retry_at"], item["endpoint"]))

    def poll_failure_code(self, exc):
        """Stable credential-free cause for a failed public collection pass."""
        if isinstance(exc, ValueError) and not str(exc).startswith("PUBLIC_HTTP_BACKOFF"):
            detail = re.sub(r"\W+", "_", str(exc)).strip("_")[:96]
            if detail:
                return (
                    "PUBLIC_" + str(getattr(self, "poll_stage", "UNKNOWN"))
                    + "_" + detail
                )
        root = self.failure_summary() or {}
        code = root.get("reason") or (
            "PUBLIC_" + str(getattr(self, "poll_stage", "UNKNOWN"))
            + "_" + type(exc).__name__
        )
        return re.sub(r"\W+", "_", code).strip("_") or type(exc).__name__

    def _candle_retry_seconds(self, retained, now=None):
        """60 s when complete, or when every still-missing minute was confirmed
        empty by the trade endpoint (retrying sooner cannot fill it); else 5 s.
        A complete history whose newest closed bar ends before the current
        minute boundary (fetched before the provider published the just-closed
        minute) also retries after 5 s, so an opening does not freeze a history
        that is a minute staler than necessary."""
        complete = retained >= 1440 and not (self.candle_cache or {}).get("error")
        if complete and now is not None:
            starts = [int(b["start"]) for b in (self.candle_cache or {}).get("candles", []) if "start" in b]
            boundary = int(now.timestamp()) // CANDLE_SECONDS * CANDLE_SECONDS
            if starts and max(starts) + CANDLE_SECONDS < boundary:
                return 5
        return 60 if complete or self.only_confirmed_empty_missing else 5

    def sampled_candles(self, now):
        if self.candle_pool is None:
            return self.candles(now)
        if self.candle_job and self.candle_job.done():
            try:
                result = self.candle_job.result()
                if isinstance(result, dict):
                    self.candle_cache = result
                    self.candle_diagnostics = dict(result.get("diagnostics", {}))
            except Exception as exc:
                self.candle_diagnostics.update(
                    status="ERROR", error_type=type(exc).__name__,
                    last_attempt_at=now.isoformat(),
                )
                self.candle_cache = {
                    **(self.candle_cache or {}),
                    "error": "CANDLE_FETCH_FAILED: " + type(exc).__name__,
                    "diagnostics": dict(self.candle_diagnostics),
                }
            self.candle_job = None
        retained = len((self.candle_cache or {}).get("candles", []))
        retry_seconds = self._candle_retry_seconds(retained, now)
        if self.candle_job is None and (
            self.candle_started is None
            or (now - self.candle_started).total_seconds() >= retry_seconds
        ):
            self.candle_started = now
            self.candle_job = self.candle_pool.submit(self.candles, now)
        return self.candle_cache or {}

    def _read_text(self, url):
        # Fixed public RSS source only; never arbitrary user URLs or auth headers.
        if url != "https://www.federalreserve.gov/feeds/press_all.xml":
            raise ValueError("Unsupported public news source")
        response = self.get(
            url,
            timeout=10,
            follow_redirects=False,
            headers={"Accept": "application/rss+xml, application/xml"},
        )
        response.raise_for_status()
        if len(response.content) > 262144:
            raise ValueError("Public feed exceeds size limit")
        return response.text

    def contract_quote(self, ticker):
        if not ticker.startswith("KXBTC15M-"):
            raise ValueError("Only KXBTC15M public quotes are supported")
        raw = self._read(KALSHI + "/markets/" + quote(ticker, safe=""))["market"]
        book = self._read(KALSHI + "/markets/" + quote(ticker, safe="") + "/orderbook")
        fixed = book.get("orderbook_fp")
        if fixed is not None:
            yes = [
                (number(float(p), 0, 1), number(float(q), 0, 1e12))
                for p, q in fixed.get("yes_dollars", [])
            ]
            no = [
                (number(float(p), 0, 1), number(float(q), 0, 1e12))
                for p, q in fixed.get("no_dollars", [])
            ]
        else:
            legacy = book.get("orderbook", {})
            yes = [
                (number(p, 0, 100) / 100, number(q, 0, 1e12)) for p, q in (legacy.get("yes") or [])
            ]
            no = [
                (number(p, 0, 100) / 100, number(q, 0, 1e12)) for p, q in (legacy.get("no") or [])
            ]
        yes = [v for v in yes if v[1] > 0]
        no = [v for v in no if v[1] > 0]
        if not yes or not no:
            raise ValueError("No executable two-sided recorded-contract book")
        y, n = max(yes), max(no)
        series = self.last_series
        return dict(
            ticker=ticker,
            observed_at=utcnow().isoformat(),
            closes_at=raw["close_time"],
            fee_type=series.get("fee_type"),
            fee_multiplier=series.get("fee_multiplier"),
            book_diagnostic=None,
            quotes={
                "up": dict(bid=y[0], ask=1 - n[0], bid_size=y[1], ask_size=n[1]),
                "down": dict(bid=n[0], ask=1 - y[0], bid_size=n[1], ask_size=y[1]),
            },
        )

    def series_metadata(self, now):
        """Cache static series rules/fees away from the one-second quote loop."""
        # Series settlement rules and fee metadata are static for the process
        # lifetime. A restart obtains them again; an hourly synchronous refresh
        # used to create an avoidable live-update stall when the endpoint slowed.
        if self.series_cache is not None:
            return self.series_cache
        series = self._read(KALSHI + "/series/KXBTC15M")["series"]
        self.series_cache = series
        self.series_cached_at = now
        return series

    def _load_orderbook(self, ticker):
        book = self._read(
            KALSHI + "/markets/" + quote(ticker, safe="") + "/orderbook"
        )
        if "orderbook_fp" in book:
            fixed = book["orderbook_fp"]
            yes = [
                (number(float(p), 0, 1), number(float(q), 0, 1e12))
                for p, q in fixed.get("yes_dollars", [])
            ]
            no = [
                (number(float(p), 0, 1), number(float(q), 0, 1e12))
                for p, q in fixed.get("no_dollars", [])
            ]
        else:
            legacy = book.get("orderbook", {})
            yes = [
                (number(p, 0, 100) / 100, number(q, 0, 1e12))
                for p, q in (legacy.get("yes") or [])
            ]
            no = [
                (number(p, 0, 100) / 100, number(q, 0, 1e12))
                for p, q in (legacy.get("no") or [])
            ]
        return {
            "ticker": ticker,
            "observed_at": utcnow().isoformat(),
            "yes": [level for level in yes if level[1] > 0],
            "no": [level for level in no if level[1] > 0],
        }

    def sampled_orderbook(self, ticker, now):
        """Refresh depth in the background so it cannot block settlement updates."""
        if self.book_pool is None:
            return self._load_orderbook(ticker)
        if self.book_job is not None and self.book_job.done():
            try:
                value = self.book_job.result()
                self.book_cache[value["ticker"]] = value
            except Exception as exc:
                self.book_cache[ticker] = {
                    "ticker": ticker, "observed_at": None, "yes": [], "no": [],
                    "error_type": type(exc).__name__,
                }
            self.book_job = None
            self.book_job_ticker = None
        cached = self.book_cache.get(ticker)
        if self.book_job is None and (
            self.book_started is None
            or (now - self.book_started).total_seconds() >= 1
            or self.book_job_ticker != ticker
        ):
            self.book_started = now
            self.book_job_ticker = ticker
            self.book_job = self.book_pool.submit(self._load_orderbook, ticker)
        return cached

    def candles(self, now):
        self.candle_diagnostics["last_attempt_at"] = now.isoformat()
        retained = len((self.candle_cache or {}).get("candles", []))
        retry_seconds = self._candle_retry_seconds(retained, now)
        if (
            self.candles_checked is not None
            and (now - self.candles_checked).total_seconds() < retry_seconds
        ):
            return self.candle_cache or {}
        self.candles_checked = now
        cutoff = int(now.timestamp()) // CANDLE_SECONDS * CANDLE_SECONDS
        try:
            merged = {}
            duplicate_intervals = []
            conflicting_duplicate_intervals = []
            source_counts = {}
            provider_attempts = []

            def add_rows(rows, source, exchange_format=False):
                starts = []
                for raw in rows:
                    if exchange_format:
                        if not isinstance(raw, (list, tuple)) or len(raw) < 6:
                            raise ValueError("Unsupported Coinbase Exchange candle schema")
                        raw = {
                            "start": raw[0], "low": raw[1], "high": raw[2],
                            "open": raw[3], "close": raw[4], "volume": raw[5],
                        }
                    start = int(raw["start"])
                    starts.append(start)
                    if start % CANDLE_SECONDS:
                        raise ValueError("Unaligned one-minute candle timestamp")
                    if not cutoff - 86400 <= start or start + CANDLE_SECONDS > cutoff:
                        continue
                    bar = {
                        key: raw[key] for key in ("start", "open", "high", "low", "close", "volume")
                    }
                    bar["start"] = start
                    bar["source"] = raw.get("source", source)
                    existing = merged.get(start)
                    if existing is not None:
                        duplicate_intervals.append(start)
                        if any(float(existing[key]) != float(bar[key]) for key in
                               ("open", "high", "low", "close", "volume")):
                            # Public candle endpoints can revise an overlapping
                            # boundary minute while we request the next missing
                            # minute. Preserve the already accepted immutable
                            # bar and record the disagreement; never discard an
                            # otherwise complete 24-hour window or replace past
                            # training input with a later revision.
                            conflicting_duplicate_intervals.append(start)
                        continue
                    merged[start] = bar
                    source_counts[bar["source"]] = source_counts.get(bar["source"], 0) + 1
                return (
                    "ASCENDING" if len(starts) < 2 or starts == sorted(starts)
                    else "DESCENDING" if starts == sorted(starts, reverse=True)
                    else "OUT_OF_ORDER"
                )

            cache_order = add_rows(
                (self.candle_cache or {}).get("candles", []), "preserved candle cache"
            )
            missing = [t for t in range(cutoff - 86400, cutoff, CANDLE_SECONDS)
                       if t not in merged]
            ranges = []
            for stamp in missing:
                if (ranges and stamp == ranges[-1][1]
                        and ranges[-1][1] - ranges[-1][0] < 288 * CANDLE_SECONDS):
                    ranges[-1][1] += CANDLE_SECONDS
                else:
                    ranges.append([stamp, stamp + CANDLE_SECONDS])
            if not ranges:
                self.only_confirmed_empty_missing = False
                self.candle_diagnostics.update(
                    status="READY", last_success_at=utcnow().isoformat(), error_type=None,
                    retained_bars=len(merged), missing_bars=0, missing_intervals=[],
                    duplicate_intervals=len(set(duplicate_intervals)),
                    conflicting_duplicate_intervals=len(
                        set(conflicting_duplicate_intervals)
                    ),
                    cache_order=cache_order, source_counts=source_counts,
                    provider_attempts=[], provider_backoffs=[], next_retry_at=None,
                )
                self.candle_cache = {
                    **(self.candle_cache or {}),
                    "candles": [merged[t] for t in sorted(merged)],
                    # The cache is an immutable view of this exact closed-minute
                    # window.  API readers must not reinterpret it against a
                    # later wall-clock minute while the next provider request is
                    # still in flight.
                    "window_cutoff": cutoff,
                    "received_at": now.isoformat(),
                    "diagnostics": dict(self.candle_diagnostics),
                }
                self.candle_cache.pop("error", None)
                return self.candle_cache
            requests = 0
            response_orders = []
            for left, right in ranges[:6]:
                start = left - CANDLE_SECONDS
                end = min(int(utcnow().timestamp()), right + CANDLE_SECONDS)
                url = (
                    "https://api.coinbase.com/api/v3/brokerage/market/products/BTC-USD/candles?"
                    + urlencode(
                        {"start": start, "end": end, "granularity": "ONE_MINUTE", "limit": 300}
                    )
                )
                requests += 1
                try:
                    response_orders.append(add_rows(
                        self._read(url)["candles"],
                        "Coinbase Advanced Trade one-minute candles",
                    ))
                    provider_attempts.append({
                        "provider": "Coinbase Advanced Trade candles",
                        "range_start": left, "range_end": right, "status": "OK",
                    })
                except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                    provider_attempts.append({
                        "provider": "Coinbase Advanced Trade candles",
                        "range_start": left, "range_end": right,
                        "status": "UNAVAILABLE", "error_type": type(exc).__name__,
                        "reason": str(exc)[:160],
                    })

            # The brokerage history endpoint occasionally omits isolated closed
            # minutes for several seconds. Fill only still-missing intervals
            # from Coinbase Exchange's independent public candle endpoint. This
            # is the same BTC-USD venue, never a fabricated interpolation.
            remaining = [t for t in range(cutoff - 86400, cutoff, CANDLE_SECONDS)
                         if t not in merged]
            fallback_ranges = []
            for stamp in remaining:
                if (fallback_ranges and stamp == fallback_ranges[-1][1]
                        and fallback_ranges[-1][1] - fallback_ranges[-1][0] < 250 * CANDLE_SECONDS):
                    fallback_ranges[-1][1] += CANDLE_SECONDS
                else:
                    fallback_ranges.append([stamp, stamp + CANDLE_SECONDS])
            for left, right in fallback_ranges[:6]:
                params = urlencode({
                    "start": datetime.fromtimestamp(left, timezone.utc).isoformat(),
                    "end": datetime.fromtimestamp(right, timezone.utc).isoformat(),
                    "granularity": CANDLE_SECONDS,
                })
                requests += 1
                try:
                    response_orders.append(add_rows(
                        self._read(COINBASE_EXCHANGE_CANDLES + "?" + params),
                        "Coinbase Exchange BTC-USD one-minute gap fill",
                        exchange_format=True,
                    ))
                    provider_attempts.append({
                        "provider": "Coinbase Exchange candles",
                        "range_start": left, "range_end": right, "status": "OK",
                    })
                except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                    provider_attempts.append({
                        "provider": "Coinbase Exchange candles",
                        "range_start": left, "range_end": right,
                        "status": "UNAVAILABLE", "error_type": type(exc).__name__,
                        "reason": str(exc)[:160],
                    })

            # Both Coinbase candle products can omit the same isolated minute.
            # Recover only from genuine timestamped public trades requested for
            # that exact closed UTC minute. A response at the provider limit is
            # rejected as potentially truncated; no OHLCV is interpolated.
            remaining = [t for t in range(cutoff - 86400, cutoff, CANDLE_SECONDS)
                         if t not in merged]
            trade_recovery = []
            self.confirmed_empty_minutes = {
                t: at for t, at in self.confirmed_empty_minutes.items() if t >= cutoff - 86400
            }

            def recently_confirmed_empty(stamp):
                at = self.confirmed_empty_minutes.get(stamp)
                return at is not None and 0 <= (now - at).total_seconds() < CONFIRMED_EMPTY_RECHECK_SECONDS

            for stamp in [t for t in remaining if recently_confirmed_empty(t)][:TRADE_RECOVERY_MAX_MINUTES]:
                trade_recovery.append({"start": stamp, "status": "CONFIRMED_NO_TRADES_RECHECK_LATER"})
            for stamp in [t for t in remaining if not recently_confirmed_empty(t)][:TRADE_RECOVERY_MAX_MINUTES]:
                try:
                    requests += 1
                    bar = self._candle_from_market_trades(stamp, cutoff)
                except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                    provider_attempts.append({
                        "provider": "Coinbase Advanced Trade market trades",
                        "range_start": stamp, "range_end": stamp + CANDLE_SECONDS,
                        "status": "UNAVAILABLE", "error_type": type(exc).__name__,
                        "reason": str(exc)[:160],
                    })
                    trade_recovery.append({
                        "start": stamp,
                        "status": "UNAVAILABLE",
                        "reason": type(exc).__name__ + ": " + str(exc)[:160],
                    })
                    continue
                if bar is None:
                    self.confirmed_empty_minutes[stamp] = now
                    provider_attempts.append({
                        "provider": "Coinbase Advanced Trade market trades",
                        "range_start": stamp, "range_end": stamp + CANDLE_SECONDS,
                        "status": "NO_VERIFIED_TRADES",
                    })
                    trade_recovery.append({
                        "start": stamp,
                        "status": "NO_VERIFIED_TRADES",
                    })
                    continue
                add_rows(
                    [bar],
                    "Coinbase Advanced Trade public market trades exact-minute recovery",
                )
                provider_attempts.append({
                    "provider": "Coinbase Advanced Trade market trades",
                    "range_start": stamp, "range_end": stamp + CANDLE_SECONDS,
                    "status": "RECOVERED", "trades": bar["trade_count"],
                })
                trade_recovery.append({
                    "start": stamp,
                    "status": "RECOVERED_FROM_VERIFIED_TRADES",
                    "trades": bar["trade_count"],
                })
            received = utcnow()
            expected = list(range(cutoff - 86400, cutoff, CANDLE_SECONDS))
            remaining = [stamp for stamp in expected if stamp not in merged]
            ordered = [merged[t] for t in expected if t in merged]
            status = "READY" if not remaining else "INCOMPLETE"
            self.only_confirmed_empty_missing = bool(remaining) and all(
                recently_confirmed_empty(t) for t in remaining
            )
            backoffs = self.retry_status([
                "https://api.coinbase.com/api/v3/brokerage/market/products/BTC-USD/candles",
                COINBASE_EXCHANGE_CANDLES,
                COINBASE_MARKET_TRADES,
            ])
            self.candle_cache = {
                "candles": ordered,
                "window_cutoff": cutoff,
                "source": "Coinbase BTC-USD public one-minute candles; Exchange endpoint fills verified gaps",
                "received_at": received.isoformat(),
                "refresh": {
                    "method": "Initial 24h preload, then exact missing-interval backfill",
                    "requests": requests,
                    "retained_bars": len(merged),
                    "maximum_requests_per_refresh": 17,
                },
                "diagnostics": {
                    "status": status, "last_attempt_at": now.isoformat(),
                    "last_success_at": received.isoformat(), "error_type": None,
                    "retained_bars": len(merged),
                    "missing_bars": len(remaining),
                    "missing_intervals": [
                        datetime.fromtimestamp(stamp, timezone.utc).isoformat()
                        for stamp in remaining[:20]
                    ],
                    "duplicate_intervals": len(set(duplicate_intervals)),
                    "conflicting_duplicate_intervals": len(
                        set(conflicting_duplicate_intervals)
                    ),
                    "cache_order": cache_order,
                    "response_orders": response_orders,
                    "trade_recovery": trade_recovery,
                    "provider_attempts": provider_attempts,
                    "provider_backoffs": backoffs,
                    "next_retry_at": backoffs[0]["next_retry_at"] if backoffs else None,
                    "source_counts": source_counts,
                    "reason": None if not remaining else
                    f"Historical providers still missing {len(remaining)}/1440 exact UTC minutes",
                },
            }
            if remaining:
                self.candle_cache["error"] = (
                    f"MISSING_CANDLES: {len(remaining)}/1440 UTC intervals unavailable after backfill"
                )
            self.candle_diagnostics = dict(self.candle_cache["diagnostics"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            retained = len((self.candle_cache or {}).get("candles", []))
            self.candle_diagnostics.update(
                status="ERROR", error_type=type(exc).__name__, retained_bars=retained,
                missing_bars=max(0, 1440 - retained),
            )
            return {
                **(self.candle_cache or {}),
                "error": "MISSING_CANDLES: public one-minute candle endpoint unavailable",
                "diagnostics": dict(self.candle_diagnostics),
            }
        return self.candle_cache

    def _candle_from_market_trades(self, start, cutoff):
        """Build one closed candle from a complete bounded public trade response."""
        start = int(start)
        end = start + CANDLE_SECONDS
        if start % CANDLE_SECONDS or end > int(cutoff):
            raise ValueError("Trade recovery requires one aligned closed minute")
        # Verified against the live endpoint on 2026-11-20: RFC3339 start/end
        # return HTTP 500 on every request, while Unix-second strings return
        # trades bounded to [start, end) in descending time order. A busy BTC
        # minute holds more than one page (2,477 trades at 2026-11-19 21:19
        # UTC), so the minute is read newest-first in pages: each next page
        # ends one second after the oldest trade seen, the overlapping second is
        # de-duplicated by trade id, and the minute is complete only when a page
        # comes back shorter than the limit. A page that cannot advance, a
        # conflicting duplicate, or running out of pages fails closed.
        by_id = {}
        page_end = end
        for _page in range(TRADE_RECOVERY_MAX_PAGES):
            url = COINBASE_MARKET_TRADES + "?" + urlencode({
                "start": str(start),
                "end": str(page_end),
                "limit": TRADE_RECOVERY_LIMIT,
            })
            # Historical public REST is outside the one-second quote path. Give
            # it a bounded ten seconds without delaying live contract collection.
            value = self._read(url, timeout=10)
            trades = value.get("trades")
            if not isinstance(trades, list):
                raise ValueError("Unsupported Coinbase market-trades schema")
            page_ids = set()
            oldest = None
            for raw in trades:
                identifier = str(raw["trade_id"])
                if identifier in page_ids:
                    raise ValueError("Duplicate market trade identifier")
                page_ids.add(identifier)
                observed = timestamp(raw["time"])
                if not start <= observed.timestamp() < min(end, page_end):
                    raise ValueError("Market trade outside requested minute")
                price = number(float(raw["price"]), 0.000001, 1e15)
                size = number(float(raw["size"]), 0.000000000000001, 1e15)
                row = (observed, identifier, price, size)
                prior = by_id.get(identifier)
                if prior is not None and prior != row:
                    raise ValueError("Conflicting market trade receipts for one identifier")
                by_id[identifier] = row
                oldest = observed if oldest is None or observed < oldest else oldest
            if len(trades) < TRADE_RECOVERY_LIMIT:
                break
            next_end = int(oldest.timestamp()) + 1
            if next_end >= page_end:
                raise ValueError("Market-trades response may be truncated")
            page_end = next_end
        else:
            raise ValueError("Market-trades response may be truncated")
        parsed = list(by_id.values())
        if not parsed:
            return None
        parsed.sort(key=lambda item: (item[0], item[1]))
        prices = [item[2] for item in parsed]
        return {
            "start": start,
            "open": prices[0],
            "high": max(prices),
            "low": min(prices),
            "close": prices[-1],
            "volume": sum(item[3] for item in parsed),
            "trade_count": len(parsed),
            "source": (
                "Coinbase Advanced Trade public market trades "
                "exact-minute recovery"
            ),
        }

    def sampled_multi_assets(self, now):
        """Run bounded discovery/history preparation away from the primary BTC poll."""
        if self.multi_asset_pool is None:
            return self.multi_asset_cache
        if self.multi_asset_job is not None and self.multi_asset_job.done():
            try:
                self.multi_asset_cache = self.multi_asset_job.result()
                self.multi_asset_diagnostics = dict(
                    self.multi_asset_cache.get("diagnostics", self.multi_asset_diagnostics)
                )
            except Exception as exc:
                self.multi_asset_diagnostics.update(
                    status="ERROR", error_type=type(exc).__name__,
                    last_attempt_at=now.isoformat(),
                    reason="Public discovery request failed; cached results retained",
                )
                self.multi_asset_cache["diagnostics"] = dict(self.multi_asset_diagnostics)
            self.multi_asset_job = None
        if self.multi_asset_job is None and (
            self.multi_asset_started is None
            or (now - self.multi_asset_started).total_seconds() >= 3
        ):
            self.multi_asset_started = now
            self.multi_asset_job = self.multi_asset_pool.submit(self._load_multi_assets, now)
        return self.multi_asset_cache

    def _load_multi_assets(self, now):
        attempted_at = utcnow().isoformat()
        rows, cursor, seen = [], None, set()
        for _ in range(10):
            params = {
                "min_close_ts": int(now.timestamp()),
                "max_close_ts": int(now.timestamp()) + 1800,
                "limit": 1000,
            }
            if cursor:
                params["cursor"] = cursor
            page = self._read(KALSHI + "/markets?" + urlencode(params))
            rows.extend(page.get("markets", []))
            cursor = page.get("cursor")
            if not cursor:
                break
            if cursor in seen:
                raise ValueError("Repeated multi-asset discovery cursor")
            seen.add(cursor)
        else:
            raise ValueError("Multi-asset discovery exceeded the safe pagination limit")
        candidates = []
        rejections = {
            "unsupported_asset_or_series": 0, "outside_effective_window": 0,
            "invalid_metadata": 0, "unverified_rules": 0,
        }
        for raw in rows:
            series_ticker = str(raw.get("series_ticker", ""))
            asset = asset_of({**raw, "series": series_ticker})
            if not asset or "15M" not in series_ticker.upper():
                rejections["unsupported_asset_or_series"] += 1
                continue
            try:
                close = timestamp(raw["close_time"])
                opened = max(timestamp(raw["open_time"]), close - timedelta(minutes=15))
                # Discover just before the effective 15-minute window so the
                # immutable history/reference snapshot is already warm when
                # MarketStrip activates the card at the opening boundary.
                if not opened - timedelta(minutes=5) <= now < close or not 60 <= (close-opened).total_seconds() <= 900:
                    rejections["outside_effective_window"] += 1
                    continue
                series = self.multi_series_cache.get(series_ticker)
                if series is None:
                    series = self._read(
                        KALSHI + "/series/" + quote(series_ticker, safe="")
                    )["series"]
                    self.multi_series_cache[series_ticker] = series
                sources = series.get("settlement_sources") or []
                source = "; ".join(str(x.get("name", "")) for x in sources if x.get("name"))
                rules = str(raw.get("rules_primary", ""))
                orientation = raw.get("strike_type") in {"greater", "greater_or_equal", "above"}
                verified = bool(
                    orientation and source and rules and "at least" in rules.lower()
                    and "average" in rules.lower()
                    and any(
                        re.search(r"\b" + re.escape(word) + r"\b", rules.upper())
                        for word in ALIASES[asset]
                    )
                )
                if not verified:
                    rejections["unverified_rules"] += 1
                candidates.append({
                    "asset": asset, "ticker": raw["ticker"], "series": series_ticker,
                    "title": raw.get("title"), "opens_at": opened.isoformat(),
                    "closes_at": close.isoformat(), "strike": raw.get("floor_strike"),
                    "mapping_verified": orientation,
                    "settlement_rules_verified": verified,
                    "settlement_reference": source or "unavailable", "rules": rules,
                    "status": "open",
                })
            except (KeyError, ValueError, TypeError, AttributeError):
                rejections["invalid_metadata"] += 1
                continue
        references = {}
        input_failures = {
            asset: "NO_CONFIGURED_INDEPENDENT_METALS_REFERENCE"
            for asset in {m["asset"] for m in candidates} & {"GOLD", "SILVER"}
        }
        histories = dict(self.multi_asset_cache.get("histories", {}))
        for asset in sorted({m["asset"] for m in candidates if m["asset"] not in {"GOLD", "SILVER"}}):
            product = asset + "-USD"
            try:
                spot = self._read(f"https://api.coinbase.com/v2/prices/{product}/spot")["data"]
                references[asset] = {
                    "price": number(float(spot["amount"]), 0.000001, 1e15),
                    "observed_at": utcnow().isoformat(),
                    "source": f"Coinbase {product} public proxy; not official settlement index",
                }
                cutoff = int(now.timestamp()) // 60 * 60
                previous = histories.get(asset, {})
                merged = {
                    int(bar["start"]): bar for bar in previous.get("candles", [])
                    if cutoff - 86400 <= int(bar["start"]) < cutoff
                }
                expected = set(range(cutoff - 86400, cutoff, 60))
                if set(merged) == expected:
                    # The immutable closed-minute window is already complete.
                    # Keep its original receipt time and avoid repeatedly
                    # downloading 1,440 bars during sub-minute spot refreshes.
                    histories[asset] = previous
                    continue
                ends = (
                    range(cutoff - 86400 + 18000, cutoff + 1, 18000)
                    if len(merged) < 1400
                    else (cutoff,)
                )
                for end in ends:
                    data = self._read(
                        "https://api.coinbase.com/api/v3/brokerage/market/products/"
                        + product + "/candles?" + urlencode({
                            "start": end - 18000, "end": end,
                            "granularity": "ONE_MINUTE", "limit": 300,
                        })
                    )
                    for bar in data.get("candles", []):
                        stamp = int(bar["start"])
                        if cutoff - 86400 <= stamp < cutoff:
                            merged[stamp] = bar
                histories[asset] = {
                    "candles": [merged[t] for t in sorted(merged)],
                    "received_at": utcnow().isoformat(),
                    "source": f"Coinbase {product} public one-minute candles",
                }
            except (KeyError, ValueError, TypeError, httpx.HTTPError) as exc:
                input_failures[asset] = type(exc).__name__
                continue
        reference_ready = sorted(references)
        history_ready = sorted(
            asset for asset, item in histories.items() if len(item.get("candles", [])) >= 1440
        )
        # This worker powers the optional *additional-market* strip.  The
        # primary KXBTC15M contract is selected by ``poll`` above and must not
        # be described as missing merely because this auxiliary scan found no
        # other compatible cards.
        diagnostics = {
            "scope": "ADDITIONAL_MARKETS_ONLY",
            "status": "READY" if candidates else "NO_ADDITIONAL_COMPATIBLE_MARKETS",
            "last_attempt_at": attempted_at, "last_success_at": utcnow().isoformat(),
            "error_type": None, "markets_scanned": len(rows),
            "compatible_markets": len(candidates), "rejections": rejections,
            "reference_ready_assets": reference_ready,
            "history_ready_assets": history_ready,
            "input_failures": input_failures,
            "reason": (
                "Compatible listings discovered; individual cards still require verified rules and opening inputs"
                if candidates else
                "No additional supported 15-minute listing was found in the current/pre-open window; the primary KXBTC15M contract is monitored separately"
            ),
        }
        return {"markets": candidates, "references": references, "histories": histories,
                "diagnostics": diagnostics}

    def resolved(self, ticker):
        data = self._read(KALSHI + "/markets/" + quote(ticker, safe=""))
        market = data.get("market", {})
        return market.get("result") if market.get("status") in {"settled", "finalized"} else None

    def enriched(self, payload, now):
        """Combine current streaming observations with unchanged REST metadata.

        Receipts retain their original times. An event never advances an older
        quote/reference timestamp or turns a metadata response into a fresh book.
        """
        result = {
            **payload,
            # The cached REST payload can be reused between polls while newer
            # socket receipts arrive. Processing must use the current cycle
            # clock or those valid receipts look future-dated and get rejected.
            # Individual REST/stream observations retain their own immutable
            # receipt timestamps below.
            "clock": now.isoformat(),
            "now": now.isoformat(),
            "coverage": dict(payload.get("coverage", {})),
        }
        result["markets"] = [dict(m) for m in payload.get("markets", [])]
        result["stream_observations"] = []
        diagnostics = {"processing_target_ms": 500, "actual_exchange_cadence": "Provider-dependent"}
        diagnostics["rest"] = {
            "status": "FAILED" if payload.get("rest_poll_failed") else "CONNECTED",
            "error_type": payload.get("rest_error_type"),
            "root_failure": self.failure_summary(),
            "note": "REST fallback never advances a cached quote timestamp",
        }
        if self.streams is not None:
            streamed = self.streams.snapshot(now)
            diagnostics["public"] = streamed.get("diagnostics", {})
            result["coverage"].update(streamed.get("feeds", {}))
            candidate = streamed.get("reference") or {}
            try:
                if (
                    candidate.get("price") is not None
                    and 0 <= (now - timestamp(candidate["observed_at"])).total_seconds() <= 5
                ):
                    result["reference"] = candidate
            except (KeyError, ValueError, TypeError, AttributeError):
                pass
            result["stream_observations"] = self.streams.drain_observations()
        for market in result["markets"]:
            if self.kalshi_stream is None:
                continue
            book = self.kalshi_stream.snapshot(market["ticker"], now)
            if book.get("status") == "LIVE" and book.get("quotes"):
                market.update(
                    quotes=book["quotes"],
                    observed_at=book["observed_at"],
                    quote_event_time=book.get("event_time"),
                    quote_source="Kalshi authenticated read-only WebSocket order book",
                    book_diagnostic=None,
                )
            diagnostics.setdefault("kalshi", {})[market["ticker"]] = {
                k: v for k, v in book.items() if k not in {"quotes", "levels"}
            }
        if self.kalshi_stream is None:
            diagnostics["kalshi"] = {
                "status": "REST_FALLBACK",
                "reason": "Kalshi book streaming requires a verified read-only connection; public book REST remains available, normally once per second",
            }
        result["streaming"] = diagnostics
        return result

    def poll(self):
        self.poll_stage = "KALSHI_MARKET_DISCOVERY"
        markets, cursor, seen = [], None, set()
        discovery_time = int(utcnow().timestamp())
        for _ in range(20):
            # Official close-time filters are compatible with an omitted status,
            # not status=open. The static open-only page can lag a rollover even
            # while a direct market reports active. Select active timestamps
            # ourselves and never infer a ticker or an unpublished threshold.
            params = {
                "series_ticker": "KXBTC15M",
                "min_close_ts": discovery_time,
                "max_close_ts": discovery_time + 1800,
                "limit": 200,
            }
            if cursor:
                params["cursor"] = cursor
            page = self._read(KALSHI + "/markets?" + urlencode(params))
            markets.extend(page["markets"])
            cursor = page.get("cursor")
            if not cursor:
                break
            if cursor in seen:
                raise ValueError("Repeated public pagination cursor")
            seen.add(cursor)
        else:
            raise ValueError("Incomplete market discovery; refusing partial selection")
        self.poll_stage = "KALSHI_SERIES_METADATA"
        series = self.series_metadata(utcnow())
        self.last_series = series
        now = utcnow()
        result = []
        sources = series.get("settlement_sources", [])
        source = "; ".join(str(item.get("name", "")) for item in sources) or "unavailable"
        self.poll_stage = "KALSHI_MARKET_VALIDATION"
        for raw in markets:
            if raw.get("status", "open") not in {"open", "active"}:
                continue
            if raw.get("series_ticker", "KXBTC15M") != "KXBTC15M":
                continue
            if not str(raw.get("ticker", "")).startswith("KXBTC15M-"):
                continue
            # Never guess the mapping of YES to UP from a ticker or title.
            orientation = raw.get("strike_type") in {"greater", "greater_or_equal", "above"}
            close = timestamp(raw["close_time"])
            start = max(timestamp(raw["open_time"]), close - timedelta(minutes=15))

            def price(name):
                return number(float(raw[name + "_dollars"]), 0, 1)

            quotes = {}
            try:
                quotes = {
                    "up": {
                        "bid": price("yes_bid"),
                        "ask": price("yes_ask"),
                        "bid_size": 0,
                        "ask_size": 0,
                    },
                    "down": {
                        "bid": price("no_bid"),
                        "ask": price("no_ask"),
                        "bid_size": 0,
                        "ask_size": 0,
                    },
                }
            except (KeyError, ValueError, TypeError):
                pass
            frozen_rules = contract_rule_snapshot(raw, series, received_at=now.isoformat())
            result.append(
                dict(
                    ticker=raw["ticker"],
                    series="KXBTC15M",
                    status="open",
                    opens_at=start.isoformat(),
                    closes_at=close.isoformat(),
                    observed_at=now.isoformat(),
                    strike=raw.get("floor_strike"),
                    strike_type=raw.get("strike_type"),
                    metadata_received_at=now.isoformat(),
                    settlement_reference=source,
                    up_definition="YES according to published contract settlement rules"
                    if orientation
                    else "unknown",
                    rules=raw.get("rules_primary", ""),
                    rules_primary=raw.get("rules_primary", ""),
                    rules_secondary=raw.get("rules_secondary", ""),
                    settlement_spec=raw.get("settlement_spec"),
                    price_level_structure=raw.get("price_level_structure"),
                    price_ranges=raw.get("price_ranges"),
                    tick_size_dollars=raw.get("tick_size_dollars"),
                    contract_rule_snapshot=(
                        frozen_rules.as_dict()
                        if hasattr(frozen_rules, "as_dict") else frozen_rules
                    ),
                    quotes=quotes,
                    fee_type=series.get("fee_type"),
                    fee_multiplier=series.get("fee_multiplier"),
                    mapping_verified=orientation,
                    comparison_operator=">="
                    if orientation and "at least" in str(raw.get("rules_primary", "")).lower()
                    else None,
                    averaging_seconds=getattr(
                        frozen_rules, "averaging_window_seconds", None
                    ),
                    averaging_rule_verified=(
                        getattr(frozen_rules, "rule_status", None)
                        == "STRUCTURED_SETTLEMENT_RULE_VERIFIED"
                    ),
                )
            )
        selected = active_market({"markets": result}, now)
        streaming_book = None
        if selected and self.kalshi_stream is not None:
            candidate = self.kalshi_stream.snapshot(selected["ticker"], now)
            if candidate.get("status") == "LIVE" and candidate.get("quotes"):
                streaming_book = candidate
                selected.update(
                    quotes=candidate["quotes"],
                    observed_at=candidate["observed_at"],
                    quote_event_time=candidate.get("event_time"),
                    book_diagnostic=None,
                    quote_source="Kalshi authenticated read-only WebSocket order book",
                )
        if selected and selected["mapping_verified"] and streaming_book is None:
            selected[
                "book_diagnostic"
            ] = "MISSING_DEPTH: public orderbook has an empty side or unsupported schema"
            try:
                book = self.sampled_orderbook(selected["ticker"], now)
                yes = (book or {}).get("yes", [])
                no = (book or {}).get("no", [])
                if yes or no:
                    selected["depth_observed_at"] = book["observed_at"]
                    quotes = {side: dict(values) for side, values in selected["quotes"].items()}
                    if yes:
                        y = max(yes)
                        quotes["up"].update(bid=y[0], bid_size=y[1])
                        quotes["down"].update(ask=round(1 - y[0], 6), ask_size=y[1])
                    if no:
                        n = max(no)
                        quotes["down"].update(bid=n[0], bid_size=n[1])
                        quotes["up"].update(ask=round(1 - n[0], 6), ask_size=n[1])
                    selected["quotes"] = quotes
                    selected["book_diagnostic"] = None
                    selected["book_depth_status"] = (
                        "COMPLETE" if yes and no else
                        "PARTIAL_NO_BIDS: YES bid depth provides executable DOWN asks; UP asks/exit depth remain unavailable"
                        if yes else
                        "PARTIAL_YES_BIDS: NO bid depth provides executable UP asks; DOWN asks/exit depth remain unavailable"
                    )
                else:
                    selected["book_diagnostic"] = (
                        "DEPTH_WARMING_UP: settlement forecast continues while executable depth loads"
                        if book is None else
                        "MISSING_DEPTH: public orderbook refresh failed; settlement forecast continues"
                        if book.get("error_type") else
                        "NO_LIQUIDITY: public orderbook contains no positive YES or NO bid levels"
                    )
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                selected["book_diagnostic"] = (
                    "MISSING_DEPTH: public orderbook unavailable ("
                    + type(exc).__name__
                    + (" HTTP " + str(status) if status else "")
                    + ")"
                )
                # Summary quotes remain visible, but they never imply known executable depth.
        reference = {
            "price": None,
            "source": "Coinbase BTC-USD spot (proxy, NOT settlement index)",
            "observed_at": None,
            "official": False,
        }
        warnings = [
            "Coinbase is a proxy, not the official settlement index. Model estimates are UNVALIDATED."
        ]
        self.poll_stage = "BTC_REFERENCE"
        streamed = self.streams.snapshot(utcnow()).get("reference") if self.streams else None
        if streamed:
            reference = streamed
        else:
            try:
                spot = self._read(COINBASE)["data"]
                if spot.get("currency") != "USD" or spot.get("base") != "BTC":
                    raise ValueError("unexpected reference currency")
                reference.update(
                    price=number(float(spot["amount"]), 0.000001, 1e12),
                    observed_at=utcnow().isoformat(),
                )
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                warnings.append(
                    "Public reference proxy unavailable; official settlement feed not connected."
                )
        self.poll_stage = "AUXILIARY_MARKETS"
        auxiliary = self.sampled_multi_assets(utcnow())
        self.poll_stage = "COMPLETE"
        return {
            "markets": result,
            "multi_asset_markets": auxiliary["markets"],
            "multi_asset_references": auxiliary["references"],
            "multi_asset_histories": auxiliary["histories"],
            "multi_asset_diagnostics": auxiliary.get("diagnostics", self.multi_asset_diagnostics),
            "reference": reference,
            "warnings": warnings,
            "mode": "PUBLIC MARKET DATA",
            "evidence": {},
            "btc_candles": self.sampled_candles(utcnow()),
            "transport_diagnostics": list(self.transport_diagnostics),
            "coverage": self.hub.snapshot(utcnow()) if self.hub else {},
        }


class ReplayFeed:
    def __init__(self, path):
        self.frames = json.loads(Path(path).read_text())
        if not isinstance(self.frames, list) or not self.frames:
            raise ValueError("Replay must be a nonempty list of frames")
        times = [timestamp(frame["now"]) for frame in self.frames]
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError("Replay timestamps must increase")
        self.index = 0
        self.last_wall = utcnow()

    def poll(self):
        index = min(self.index, len(self.frames) - 1)
        frame = self.frames[index]
        now = timestamp(frame["now"])
        if self.index >= len(self.frames):
            now += utcnow() - self.last_wall
        else:
            self.last_wall = utcnow()
        self.index += 1
        return {**frame, "mode": "REPLAY / SIMULATED", "clock": now.isoformat()}


def active_market(payload, now):
    candidates = []
    for market in payload.get("markets", []):
        if market.get("series") != "KXBTC15M" or market.get("status") != "open":
            continue
        start, end = timestamp(market["opens_at"]), timestamp(market["closes_at"])
        if 0 < (end - start).total_seconds() <= 900 and start <= now < end:
            candidates.append(market)
    return candidates[0] if len(candidates) == 1 else None


def levels(entry, multiplier, target, stop):
    """Hypothetical exit bids for requested net thresholds, including both fees."""
    prices = [
        (cent / 100, cent / 100 - entry - fee(entry, multiplier) - fee(cent / 100, multiplier))
        for cent in range(101)
    ]
    targets = [bid for bid, pnl in prices if pnl >= target - 1e-10]
    stops = [bid for bid, pnl in prices if pnl <= -stop + 1e-10]
    return (min(targets) if targets else None, max(stops) if stops else None)


def analyze(payload, now, target=0.05, stop=0.03, horizon=60, model_result=None, model_info=None):
    market = active_market(payload, now)
    result = (
        model_result
        if model_result is not None
        else evaluate(payload, now=now, target=target, stop=stop, horizon=horizon)
    )
    if market and not market.get("mapping_verified", True):
        result = Display("WAIT", "YES/UP settlement mapping unverified")
    stale = True
    if market:
        age = (now - timestamp(market["observed_at"])).total_seconds()
        stale = not 0 <= age <= 5
    direction = "UNCLEAR"
    if result.settlement_up is not None and not stale:
        sensitivity = (model_info or {}).get(
            "settlement_probability_sensitivity", [result.settlement_up, result.settlement_up]
        )
        if result.settlement_up >= 0.6 and sensitivity[0] >= 0.6:
            direction = "UP"
        elif result.settlement_up <= 0.4 and sensitivity[1] <= 0.4:
            direction = "DOWN"
    plans = {}
    if market and not stale and market.get("mapping_verified", True):
        try:
            multiplier = number(market["fee_multiplier"], 0, 100)
            if market["fee_type"] not in {"quadratic", "quadratic_with_maker_fees"}:
                raise ValueError("unknown fees")
            for side in ("up", "down"):
                bid = number(market["quotes"][side]["bid"], 0, 1)
                entry = number(market["quotes"][side]["ask"], max(0.000001, bid), 0.999999)
                target_bid, stop_bid = levels(entry, multiplier, target, stop)
                plans[side] = dict(
                    entry=entry,
                    target_bid=target_bid,
                    stop_bid=stop_bid,
                    net_target=target,
                    net_stop=stop,
                    holding_seconds=horizon,
                    probability=getattr(result, "scalp_" + side),
                    multiplier=multiplier,
                    entry_fee=fee(entry, multiplier),
                )
        except (KeyError, ValueError, TypeError):
            plans = {}
    available = [
        (side, plan["probability"])
        for side, plan in plans.items()
        if plan["probability"] is not None
        and plan["probability"] >= 0.6
        and plan["target_bid"] is not None
    ]
    available.sort(key=lambda item: item[1], reverse=True)
    scalp = "WAIT"
    if (
        result.status != "WAIT"
        and available
        and (len(available) == 1 or available[0][1] > available[1][1])
    ):
        scalp = available[0][0].upper() + " SCALP"
    scalp_lean = (
        ("SCALP " + available[0][0].upper())
        if available and (len(available) == 1 or available[0][1] > available[1][1])
        else "WAIT"
    )
    edges = {}
    if model_info and model_info.get("enabled") and market and not stale:
        edges = assess_edges(market, result, model_info, now)
        scalp = edges["scalp_call"]
        for side, plan in plans.items():
            execution = model_info.get("execution_assumptions", {})
            slip = execution.get("slippage_per_leg", 0.01)
            delay = execution.get("manual_delay_seconds", 3)
            cap = plan["entry"] + slip
            if cap >= 1:
                continue
            plan.update(
                display_ask=plan["entry"],
                entry=cap,
                entry_fee=fee(cap, plan["multiplier"]),
                manual_delay=delay,
                slippage=slip,
                model_version=model_info.get("version"),
            )
            target_bid, stop_bid = levels(cap, plan["multiplier"], target, stop)
            plan["target_bid"] = (
                target_bid + slip if target_bid is not None and target_bid + slip <= 1 else None
            )
            plan["stop_bid"] = (
                stop_bid + slip if stop_bid is not None and stop_bid + slip <= 1 else None
            )
    overall_reason = (model_info or {}).get("overall_reason", result.reason)
    scalp_reason = (model_info or {}).get("scalp_reason", result.reason)
    if stale:
        overall_reason = (
            scalp_reason
        ) = "STALE_OR_MISSING_CONTRACT: fresh unique contract snapshot required"
    elif result.settlement_up is not None and direction == "UNCLEAR":
        overall_reason += (
            "; UNCLEAR: probability/basis sensitivity does not support a 60% directional lean"
        )
    if (
        not stale
        and result.scalp_up is not None
        and result.scalp_down is not None
        and scalp == "WAIT"
    ):
        scalp_reason += "; WAIT: no unique side at or above 60% with a feasible target"
    if edges:
        scalp_reason += "; " + (
            "; ".join(
                side.upper() + ": " + data["reason"]
                for side, data in edges.get("scalp", {}).items()
            )
            or "WAIT: cost-adjusted scalp estimates unavailable"
        )
    comparison = {}
    if market and not stale:
        q = market.get("quotes", {}).get("up", {})
        if q.get("bid") is not None and q.get("ask") is not None:
            implied = (q["bid"] + q["ask"]) / 2
            comparison = {
                "market_implied_up": implied,
                "market_implied_down": 1 - implied,
                "market_bid_ask_range": [q["bid"], q["ask"]],
                "model_minus_market": result.settlement_up - implied
                if result.settlement_up is not None
                else None,
                "note": "Market-implied quote price, not a calibrated win probability; not a settlement model input.",
            }
    return dict(
        market_comparison=comparison,
        transport_diagnostics=payload.get("transport_diagnostics", []),
        edges=edges,
        scalp_lean=scalp_lean,
        settlement_qualification="WAIT" if edges else "UNVERIFIED",
        model=model_info or {"version": "uploaded-scenarios", "validated": False},
        now=now.isoformat(),
        mode=payload.get("mode", "REPLAY / SIMULATED"),
        market=market,
        reference=payload.get("reference", {}),
        stale=stale,
        remaining_seconds=max(0, (timestamp(market["closes_at"]) - now).total_seconds())
        if market
        else 0,
        direction=direction,
        scalp=scalp,
        estimate=asdict(result),
        plans=plans,
        warnings=payload.get("warnings", []),
        explanation=overall_reason,
        scalp_explanation=scalp_reason,
    )


class Journal:
    """Append-only predictions and explicitly counterfactual one-contract probes."""

    def __init__(self, path):
        self.path = str(path)
        self._last_candle_batch = None
        self._feed_candle_high_water = {}
        self._last_learning_sample = {}
        self._strategy_cache = None
        self._strategy_cache_lock = threading.Lock()
        self._opening_direction_memo = {}
        self._opening_direction_lock = threading.Lock()
        try:
            existing_size = Path(self.path).stat().st_size
        except FileNotFoundError:
            existing_size = 0
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS predictions (
                    id INTEGER PRIMARY KEY, mode TEXT, ticker TEXT, timestamp TEXT,
                    direction TEXT, scalp TEXT, probability_up REAL, probability_down REAL,
                    payload TEXT, settlement_up INTEGER, UNIQUE(mode,ticker,timestamp));
                CREATE TABLE IF NOT EXISTS simulations (
                    id INTEGER PRIMARY KEY, prediction_id INTEGER, mode TEXT, ticker TEXT,
                    side TEXT, started_at TEXT, last_at TEXT, deadline TEXT,
                    entry REAL, entry_fee REAL, multiplier REAL, target REAL, stop REAL,
                    last_bid REAL, status TEXT, exit_at TEXT, exit_bid REAL, exit_fee REAL,
                    net_pnl REAL, real_fill INTEGER NOT NULL DEFAULT 0 CHECK(real_fill=0),
                    probability REAL, UNIQUE(prediction_id,side));
            """
            )

            columns = {row[1] for row in db.execute("PRAGMA table_info(simulations)")}
            additions = {
                "eligible_at": "TEXT",
                "entry_cap": "REAL",
                "manual_delay": "INTEGER NOT NULL DEFAULT 0",
                "slippage": "REAL NOT NULL DEFAULT 0",
                "holding_seconds": "INTEGER",
                "model_version": "TEXT NOT NULL DEFAULT 'legacy-immediate-probe'",
                "execution_at": "TEXT",
                "call_at_prediction": "TEXT",
            }
            for name, spec in additions.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE simulations ADD COLUMN {name} {spec}")
            prediction_columns = {r[1] for r in db.execute("PRAGMA table_info(predictions)")}
            for name, spec in {
                "settlement_origin": "TEXT NOT NULL DEFAULT 'legacy_unknown'",
                "settled_at": "TEXT",
                "outcome_last_attempt": "TEXT",
            }.items():
                if name not in prediction_columns:
                    db.execute(f"ALTER TABLE predictions ADD COLUMN {name} {spec}")
            db.execute(
                "CREATE TABLE IF NOT EXISTS dashboard_migrations (name TEXT PRIMARY KEY,value TEXT)"
            )
            summary_migration = db.execute(
                "SELECT value FROM dashboard_migrations WHERE name=?",
                (CONTRACT_SUMMARY_MIGRATION,),
            ).fetchone()
            backfill_summaries = (
                existing_size <= LIVE_JOURNAL_MAINTENANCE_LIMIT_BYTES
                and (summary_migration is None or summary_migration[0] != "complete")
            )
            prediction_engine.create(db, migrate_contract_summaries=backfill_summaries)
            if backfill_summaries:
                db.execute(
                    "INSERT OR REPLACE INTO dashboard_migrations(name,value) VALUES (?,?)",
                    (CONTRACT_SUMMARY_MIGRATION, "complete"),
                )
            scalp_paper.create_schema(db)
            edge_scanner.create_schema(db)
            strategy_paper.create_schema(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS forecast_outcomes (ticker TEXT,origin TEXT,observed_at TEXT,outcome INTEGER,PRIMARY KEY(ticker,origin))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS feed_observations (source TEXT,timestamp TEXT,payload TEXT,PRIMARY KEY(source,timestamp))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS btc_candles (source TEXT,start INTEGER,payload TEXT,first_received_at TEXT,PRIMARY KEY(source,start))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS feed_candles (source TEXT,start INTEGER,payload TEXT,first_received_at TEXT,PRIMARY KEY(source,start))"
            )
            # Keep startup schema-only.  Building a missing index over a large
            # preserved journal can take minutes and used to prevent the live
            # feed worker from starting at all.  Existing indexes remain in
            # use; missing performance indexes are assessed by
            # ensure_performance_indexes() after live workers start. Large live
            # journals defer construction rather than blocking ingestion.
            db.executescript(
                """CREATE TABLE IF NOT EXISTS settlement_queue (
                    mode TEXT,ticker TEXT,closes_at TEXT,last_attempt TEXT,resolved INTEGER DEFAULT 0,
                    PRIMARY KEY(mode,ticker));
                CREATE TABLE IF NOT EXISTS dashboard_migrations (name TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS dashboard_settings (name TEXT PRIMARY KEY,payload TEXT);
                CREATE TABLE IF NOT EXISTS opening_input_snapshots (
                    mode TEXT NOT NULL,ticker TEXT NOT NULL,opens_at TEXT NOT NULL,
                    captured_at TEXT NOT NULL,finalized INTEGER NOT NULL,payload TEXT NOT NULL,
                    PRIMARY KEY(mode,ticker));
                CREATE TRIGGER IF NOT EXISTS opening_input_snapshots_no_update
                    BEFORE UPDATE ON opening_input_snapshots BEGIN
                    SELECT RAISE(ABORT,'Opening input snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS opening_input_snapshots_no_delete
                    BEFORE DELETE ON opening_input_snapshots BEGIN
                    SELECT RAISE(ABORT,'Opening input snapshots are immutable'); END;
                CREATE TABLE IF NOT EXISTS opening_quote_snapshots (
                    mode TEXT NOT NULL,ticker TEXT NOT NULL,observed_at TEXT NOT NULL,
                    opens_at TEXT NOT NULL,seconds_from_open REAL NOT NULL,
                    up_bid REAL,up_ask REAL,down_bid REAL,down_ask REAL,
                    up_ask_size REAL,down_ask_size REAL,fee_multiplier REAL,fee_type TEXT,
                    quote_event_time TEXT,payload TEXT NOT NULL,
                    PRIMARY KEY(mode,ticker,observed_at));
                CREATE TRIGGER IF NOT EXISTS opening_quote_snapshots_no_update
                    BEFORE UPDATE ON opening_quote_snapshots BEGIN
                    SELECT RAISE(ABORT,'Opening quote snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS opening_quote_snapshots_no_delete
                    BEFORE DELETE ON opening_quote_snapshots BEGIN
                    SELECT RAISE(ABORT,'Opening quote snapshots are immutable'); END;
                CREATE TABLE IF NOT EXISTS preopen_reference_ticks (
                    mode TEXT NOT NULL,source TEXT NOT NULL,received_at TEXT NOT NULL,
                    price REAL NOT NULL,opens_at TEXT NOT NULL,persisted_at TEXT NOT NULL,
                    PRIMARY KEY(mode,opens_at,source,received_at));
                CREATE TRIGGER IF NOT EXISTS preopen_reference_ticks_no_update
                    BEFORE UPDATE ON preopen_reference_ticks BEGIN
                    SELECT RAISE(ABORT,'Pre-opening reference receipts are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS preopen_reference_ticks_no_delete
                    BEFORE DELETE ON preopen_reference_ticks BEGIN
                    SELECT RAISE(ABORT,'Pre-opening reference receipts are immutable'); END;
                CREATE TABLE IF NOT EXISTS learning_contract_reviews (
                    ticker TEXT NOT NULL,origin TEXT NOT NULL,observed_at TEXT NOT NULL,
                    outcome INTEGER NOT NULL,payload TEXT NOT NULL,
                    PRIMARY KEY(ticker,origin));
                CREATE TABLE IF NOT EXISTS multi_asset_openings (
                    mode TEXT NOT NULL,ticker TEXT NOT NULL,asset TEXT NOT NULL,
                    opens_at TEXT NOT NULL,generated_at TEXT NOT NULL,data_cutoff TEXT NOT NULL,
                    direction TEXT NOT NULL,probability_up REAL,status TEXT NOT NULL,payload TEXT NOT NULL,
                    outcome INTEGER,settled_at TEXT,PRIMARY KEY(mode,ticker));
                CREATE TABLE IF NOT EXISTS intelligence_minute_memory (
                    mode TEXT NOT NULL,ticker TEXT NOT NULL,minute_start TEXT NOT NULL,
                    first_observed_at TEXT NOT NULL,last_observed_at TEXT NOT NULL,
                    samples INTEGER NOT NULL,first_payload TEXT NOT NULL,last_payload TEXT NOT NULL,
                    PRIMARY KEY(mode,ticker,minute_start));
                CREATE TABLE IF NOT EXISTS ai_signal_markers (
                    id INTEGER PRIMARY KEY,marker_key TEXT NOT NULL UNIQUE,
                    ticker TEXT NOT NULL,signal_type TEXT NOT NULL,created_at TEXT NOT NULL,
                    btc_price REAL NOT NULL,contract_price REAL,probability REAL,
                    after_cost_edge REAL,reason TEXT NOT NULL,data_freshness TEXT NOT NULL,
                    risk_status TEXT NOT NULL,experimental INTEGER NOT NULL,
                    fingerprint TEXT NOT NULL UNIQUE,payload TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS ai_signal_markers_no_update
                    BEFORE UPDATE ON ai_signal_markers BEGIN
                    SELECT RAISE(ABORT,'AI signal markers are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS ai_signal_markers_no_delete
                    BEFORE DELETE ON ai_signal_markers BEGIN
                    SELECT RAISE(ABORT,'AI signal markers are immutable'); END;
                """
            )

    def ensure_performance_indexes(self):
        """Create optional indexes away from startup and live ingestion.

        Each statement commits independently.  A crash or interruption leaves
        the journal valid and the next run resumes with the remaining index.
        No historical row is rewritten or deleted.
        """
        statements = (
            "CREATE INDEX IF NOT EXISTS predictions_ticker_mode ON predictions(ticker,mode)",
            "CREATE INDEX IF NOT EXISTS predictions_mode_id ON predictions(mode,id DESC)",
            "CREATE INDEX IF NOT EXISTS simulations_pending ON simulations(status)",
            "CREATE INDEX IF NOT EXISTS simulations_probe ON simulations(mode,ticker,side,id DESC)",
            "CREATE INDEX IF NOT EXISTS simulations_prediction ON simulations(prediction_id,id DESC)",
            "CREATE INDEX IF NOT EXISTS btc_candles_start ON btc_candles(start DESC)",
            "CREATE INDEX IF NOT EXISTS settlement_due ON settlement_queue(mode,resolved,closes_at)",
            "CREATE INDEX IF NOT EXISTS opening_input_snapshots_open ON opening_input_snapshots(mode,opens_at)",
            "CREATE INDEX IF NOT EXISTS multi_asset_asset_open ON multi_asset_openings(asset,opens_at)",
            "CREATE INDEX IF NOT EXISTS btc_engine_contracts_close ON btc_engine_contracts(closes_at DESC,mode,ticker)",
            "CREATE INDEX IF NOT EXISTS scalp_book_mode_id ON scalp_book_observations(mode,id DESC)",
            "CREATE INDEX IF NOT EXISTS scalp_book_ticker_time ON scalp_book_observations(mode,ticker,recorded_at)",
            "CREATE INDEX IF NOT EXISTS edge_observations_close ON edge_observations(mode,closes_at)",
            "CREATE INDEX IF NOT EXISTS preopen_reference_ticks_open ON preopen_reference_ticks(mode,opens_at)",
        )
        with self.read() as db:
            existing = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                )
            }
        requested = {
            statement.split(" ON ", 1)[0].rsplit(" ", 1)[-1]: statement
            for statement in statements
        }
        missing = {name: statement for name, statement in requested.items() if name not in existing}
        # Index construction is an SQLite writer and can delay journal writes
        # even in WAL mode. Never build over a large live journal. The
        # credential-safe diagnostic reports missing names for planned offline
        # maintenance; existing installations normally already have them.
        size = Path(self.path).stat().st_size if Path(self.path).exists() else 0
        with self.read() as db:
            summary_migration = db.execute(
                "SELECT value FROM dashboard_migrations WHERE name=?",
                (CONTRACT_SUMMARY_MIGRATION,),
            ).fetchone()
        summary_backfill_deferred = (
            size > LIVE_JOURNAL_MAINTENANCE_LIMIT_BYTES
            and (summary_migration is None or summary_migration[0] != "complete")
        )
        deferred = ["btc_engine_contract_summaries"] if summary_backfill_deferred else []
        if missing and size > LIVE_JOURNAL_MAINTENANCE_LIMIT_BYTES:
            return {
                "status": "DEFERRED_LARGE_LIVE_JOURNAL",
                "database_bytes": size,
                "missing": sorted(missing),
                "created": [],
                "deferred": deferred,
            }
        completed = []
        for name, statement in missing.items():
            with self.connect() as db:
                db.execute(statement)
            completed.append(name)
        return {
            "status": (
                "DEFERRED_LARGE_LIVE_JOURNAL" if summary_backfill_deferred else "READY"
            ),
            "database_bytes": size,
            "missing": [],
            "created": completed,
            "deferred": deferred,
        }

    def _learning_sample_due(self, state, interval=1.0):
        """At most one dense learning snapshot/second/contract; rollovers are immediate."""
        market = state.get("market") or {}
        ticker = market.get("ticker")
        if not ticker:
            return False
        now = timestamp(state["now"])
        key = (state.get("mode"), ticker)
        prior = self._last_learning_sample.get(key)
        if prior is not None and 0 <= (now - prior).total_seconds() < interval:
            return False
        self._last_learning_sample = {key: now}
        return True

    def record_candles(self, data, now):
        if not data or not data.get("source"):
            return
        batch = (data.get("source"), data.get("received_at"))
        if batch == self._last_candle_batch:
            return
        with self.connect() as db:
            for bar in data.get("candles", []):
                try:
                    start = int(bar["start"])
                    if start + 60 > min(
                        now.timestamp(), timestamp(data["received_at"]).timestamp()
                    ):
                        continue
                    db.execute(
                        "INSERT OR IGNORE INTO btc_candles VALUES (?,?,?,?)",
                        (data["source"], start, json.dumps(bar), data["received_at"]),
                    )
                except (KeyError, ValueError, TypeError):
                    continue

        self._last_candle_batch = batch

    def recover_recorded_candles(self, data, as_of):
        """Fill exact gaps from previously receipt-proven Coinbase candles.

        The public candle APIs occasionally omit an interval that an earlier
        response already delivered.  Those immutable rows are authoritative
        provider observations, not interpolations.  Only rows first received
        by ``as_of`` are eligible, so this method cannot introduce post-cutoff
        information into an opening snapshot.
        """
        if not isinstance(data, dict):
            return data
        as_of = as_of.astimezone(UTC) if isinstance(as_of, datetime) else timestamp(as_of)
        cutoff = int(as_of.timestamp()) // CANDLE_SECONDS * CANDLE_SECONDS
        expected = list(range(cutoff - 86400, cutoff, CANDLE_SECONDS))
        expected_set = set(expected)
        merged = {}
        duplicates = set()
        for raw in data.get("candles", []):
            try:
                start = int(raw["start"])
                if start not in expected_set or start % CANDLE_SECONDS:
                    continue
                if start in merged:
                    duplicates.add(start)
                    continue
                # Validate numeric OHLCV before allowing a bar into a model
                # history.  Preserve the provider payload without rewriting it.
                for key in ("open", "high", "low", "close", "volume"):
                    number(float(raw[key]), 0, 1e15)
                if float(raw["low"]) > float(raw["high"]):
                    continue
                merged[start] = dict(raw)
            except (KeyError, TypeError, ValueError, OverflowError):
                continue

        missing = expected_set - set(merged)
        recovered_sources = {}
        recovered = 0
        if missing:
            placeholders = ",".join("?" for _ in missing)
            with self.read() as db:
                rows = db.execute(
                    f"""SELECT source,start,payload,first_received_at
                        FROM btc_candles
                        WHERE start IN ({placeholders})
                          AND source LIKE 'Coinbase%'
                          AND julianday(first_received_at)<=julianday(?)
                        ORDER BY start,first_received_at,source""",
                    (*sorted(missing), as_of.isoformat()),
                ).fetchall()
            for row in rows:
                start = int(row["start"])
                if start in merged:
                    continue
                try:
                    bar = json.loads(row["payload"])
                    if int(bar["start"]) != start:
                        continue
                    for key in ("open", "high", "low", "close", "volume"):
                        number(float(bar[key]), 0, 1e15)
                    if float(bar["low"]) > float(bar["high"]):
                        continue
                except (json.JSONDecodeError, KeyError, TypeError, ValueError, OverflowError):
                    continue
                merged[start] = bar
                recovered += 1
                recovered_sources[row["source"]] = recovered_sources.get(row["source"], 0) + 1

        remaining = [start for start in expected if start not in merged]
        diagnostics = dict(data.get("diagnostics") or {})
        diagnostics.update(
            status="READY" if not remaining else "INCOMPLETE",
            retained_bars=len(merged),
            missing_bars=len(remaining),
            missing_intervals=[
                datetime.fromtimestamp(start, UTC).isoformat() for start in remaining[:20]
            ],
            journal_recovery={
                "status": "RECOVERED" if recovered else "NO_ELIGIBLE_RECORDED_GAPS",
                "bars": recovered,
                "sources": recovered_sources,
                "cutoff": as_of.isoformat(),
                "rule": "first_received_at must be at or before cutoff",
            },
            duplicate_intervals=max(
                int(diagnostics.get("duplicate_intervals") or 0), len(duplicates)
            ),
            reason=(
                None if not remaining else
                f"Historical providers and receipt-proven journal still missing {len(remaining)}/1440 exact UTC minutes"
            ),
        )
        result = {
            **data,
            "candles": [merged[start] for start in expected if start in merged],
            "diagnostics": diagnostics,
        }
        if remaining:
            result["error"] = (
                f"MISSING_CANDLES: {len(remaining)}/1440 UTC intervals unavailable after authoritative recovery"
            )
        else:
            result.pop("error", None)
        return result

    def record_ai_signal_markers(self, state):
        """Append new non-repainting signals; never mutate prior markers."""
        from .signal_chart import marker_is_chronological, markers_from_state

        markers = markers_from_state(state)
        if not markers:
            return 0
        inserted = 0
        with self.connect() as db:
            for marker in markers:
                if not marker_is_chronological(marker, state.get("now")):
                    continue
                payload = json.dumps(marker, allow_nan=False, separators=(",", ":"))
                cursor = db.execute(
                    """INSERT OR IGNORE INTO ai_signal_markers
                    (marker_key,ticker,signal_type,created_at,btc_price,contract_price,
                     probability,after_cost_edge,reason,data_freshness,risk_status,
                     experimental,fingerprint,payload)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        marker["marker_key"], marker["ticker"], marker["signal_type"],
                        marker["timestamp"], marker["btc_price"], marker.get("contract_price"),
                        marker.get("probability"), marker.get("after_cost_edge"),
                        marker.get("reason") or "No reason recorded", marker["data_freshness"],
                        marker.get("risk_status") or "UNAVAILABLE", bool(marker["experimental"]),
                        marker["fingerprint"], payload,
                    ),
                )
                inserted += cursor.rowcount
        return inserted

    def signal_chart(self, interval_seconds, limit=240, ticker=None, candle_fallback=None):
        """Return bounded closed bars and immutable markers for dashboard use."""
        from .signal_chart import (
            MAX_CHART_BARS,
            SUPPORTED_INTERVALS,
            aggregate_candles,
            normalize_recorded_candle,
        )

        if interval_seconds not in SUPPORTED_INTERVALS:
            return {
                "status": "INTERVAL_UNAVAILABLE",
                "reason": (
                    "Verified Coinbase one-minute OHLCV cannot be subdivided into real "
                    "15-second candles. Timestamped sub-minute trades with complete "
                    "interval coverage have not been recorded, so no bars are fabricated."
                ),
                "required_data": "Continuous timestamped sub-minute trades with volume and receipt-time validation",
                "available_source": "Recorded Coinbase closed one-minute OHLCV",
                "interval_seconds": interval_seconds,
                "bars": [], "markers": [],
            }
        limit = max(30, min(MAX_CHART_BARS, int(limit)))
        source_limit = min(1600, limit * (interval_seconds // 60) + interval_seconds // 60)
        with self.read() as db:
            rows = db.execute(
                """SELECT payload FROM btc_candles WHERE source LIKE 'Coinbase%'
                ORDER BY start DESC LIMIT ?""",
                (source_limit * 3,),
            ).fetchall()
            if ticker:
                marker_rows = db.execute(
                    "SELECT payload FROM ai_signal_markers WHERE ticker=? ORDER BY id DESC LIMIT 500",
                    (ticker,),
                ).fetchall()
            else:
                marker_rows = db.execute(
                    "SELECT payload FROM ai_signal_markers ORDER BY id DESC LIMIT 500"
                ).fetchall()
            performance_rows = db.execute(
                """SELECT m.ticker,m.signal_type,m.probability,m.after_cost_edge,o.outcome
                FROM ai_signal_markers m LEFT JOIN forecast_outcomes o
                ON o.ticker=m.ticker AND o.origin='official'
                WHERE m.signal_type IN ('BUY UP','BUY DOWN') ORDER BY m.id"""
            ).fetchall()
            official_contracts = db.execute(
                "SELECT COUNT(*) FROM forecast_outcomes WHERE origin='official'"
            ).fetchone()[0]
            snapshot_row = db.execute(
                """SELECT payload FROM opening_input_snapshots
                WHERE mode='PUBLIC MARKET DATA'
                ORDER BY opens_at DESC LIMIT 1"""
            ).fetchone()
        unique = {}
        invalid_payloads = 0
        for row in rows:
            try:
                bar = normalize_recorded_candle(json.loads(row[0]))
                if bar is None:
                    invalid_payloads += 1
                    continue
                unique.setdefault(bar["start"], bar)
            except (KeyError, ValueError, TypeError, json.JSONDecodeError):
                invalid_payloads += 1
                continue
        fallback_used = False
        fallback_kind = None
        if not unique and isinstance(candle_fallback, dict):
            # The verified 24-hour preload can complete before its first
            # asynchronous journal write. Render those same closed source bars
            # during that startup window; markers remain journal-only and
            # immutable. No candle is interpolated or fabricated.
            for bar in candle_fallback.get("candles", []):
                normalized = normalize_recorded_candle(bar)
                if normalized is not None:
                    unique.setdefault(normalized["start"], normalized)
            fallback_used = bool(unique)
            fallback_kind = "LIVE_VERIFIED_PRELOAD" if fallback_used else None
        if not unique and snapshot_row:
            # Opening snapshots contain the immutable, receipt-proven candle
            # window used at that contract's cutoff. They are a safe durable
            # startup seed when the additive chart table has not populated;
            # timestamps are preserved and no later observation is backfilled.
            try:
                saved = json.loads(snapshot_row[0])
                history = saved.get("history") or {}
                for bar in history.get("candles", []):
                    normalized = normalize_recorded_candle(bar)
                    if normalized is not None:
                        unique.setdefault(normalized["start"], normalized)
                fallback_used = bool(unique)
                fallback_kind = "IMMUTABLE_OPENING_SNAPSHOT" if fallback_used else None
            except (KeyError, ValueError, TypeError, json.JSONDecodeError):
                pass
        bars = aggregate_candles(list(unique.values()), interval_seconds)[-limit:]
        markers = [json.loads(row[0]) for row in reversed(marker_rows)]
        settled = [row for row in performance_rows if row[4] in (0, 1)]
        correct = sum(
            (row[1] == "BUY UP" and row[4] == 1)
            or (row[1] == "BUY DOWN" and row[4] == 0)
            for row in settled
        )
        pnl = []
        for _ticker, signal_type, probability, edge, outcome in settled:
            if all(type(value) in (int, float) for value in (probability, edge)):
                side_probability = probability if signal_type == "BUY UP" else 1 - probability
                estimated_cost = side_probability - edge
                if 0 < estimated_cost < 1:
                    won = outcome == (1 if signal_type == "BUY UP" else 0)
                    pnl.append((1 if won else 0) - estimated_cost)
        from .scores import wilson_interval

        marker_performance = {
            "actionable_signals": len(performance_rows),
            "independently_settled_signals": len(settled),
            "correct": correct,
            "incorrect": len(settled) - correct,
            "directional_accuracy": correct / len(settled) if settled else None,
            "accuracy_interval_95": wilson_interval(correct, len(settled)),
            "market_coverage": (
                len({row[0] for row in performance_rows}) / official_contracts
                if official_contracts
                else None
            ),
            "counterfactual_after_cost_pnl": sum(pnl) if pnl else None,
            "counterfactual_after_cost_samples": len(pnl),
            "actual_realized_results": None,
            "actual_results_reason": "Actual read-only account fills remain separate from chart-marker counterfactuals",
            "edge_status": "edge unverified",
        }
        return {
            "status": "READY" if bars else "NO_RECORDED_CANDLES",
            "interval_seconds": interval_seconds,
            "interval": SUPPORTED_INTERVALS[interval_seconds],
            "bars": bars,
            "markers": markers,
            "performance": marker_performance,
            "non_repainting": True,
            "source": (
                "Verified live Coinbase preload; candle-table persistence pending"
                if fallback_kind == "LIVE_VERIFIED_PRELOAD"
                else "Immutable receipt-proven opening candle snapshot"
                if fallback_kind == "IMMUTABLE_OPENING_SNAPSHOT"
                else "Recorded Coinbase BTC-USD closed one-minute candles"
            ),
            "journal_persistence_pending": fallback_used,
            "fallback_kind": fallback_kind,
            "latest_bar_start": bars[-1]["start"] if bars else None,
            "candle_diagnostics": {
                "queried_rows": len(rows),
                "valid_unique_candles": len(unique),
                "invalid_payloads": invalid_payloads,
                "database_path": str(self.path),
            },
            "reason": (
                None
                if bars
                else "RECORDED_CANDLE_PAYLOADS_INVALID"
                if rows
                else "NO_MATCHING_RECORDED_CANDLES"
            ),
            "note": "Markers are append-only receipt-time records. Chart history is not an official settlement index.",
        }

    @staticmethod
    def _minute_memory_payload(state):
        """Compact as-of intelligence evidence; no outcome or model mutation."""
        market = state.get("market") or {}
        model = state.get("model") or {}
        engine = state.get("prediction_engine") or {}
        payload = {
            "observed_at": state["now"],
            "data_cutoff": engine.get("data_cutoff", state["now"]),
            "ticker": market.get("ticker"),
            "stale": bool(state.get("stale", True)),
            "threshold": market.get("strike"),
            "reference": {
                key: state.get("reference", {}).get(key)
                for key in ("price", "observed_at", "event_time", "source")
            },
            "quotes": {
                side: {
                    key: market.get("quotes", {}).get(side, {}).get(key)
                    for key in ("bid", "ask", "bid_size", "ask_size")
                }
                for side in ("up", "down")
            },
            "probability_up": engine.get("up"),
            "model_version": engine.get("version", model.get("version")),
            "candidate_features": model.get("candidate_features", {}).get("values", {}),
            "multi_timeframe_context": model.get("multi_timeframe_context", {}),
            "binary_contract_context": model.get("binary_contract_context", {}),
            "memory_role": (
                "Receipt-proven shadow evidence. Outcomes are joined only after official "
                "settlement; this row cannot update or activate model weights."
            ),
        }
        encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"))
        if len(encoded) > 32768:
            payload["multi_timeframe_context"] = {
                "closed_candle_trends": model.get("multi_timeframe_context", {}).get(
                    "closed_candle_trends", {}
                )
            }
            encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"))
        if len(encoded) > 32768:
            raise ValueError("Compact minute intelligence memory exceeded 32 KiB")
        return encoded

    def connect(self):
        return storage_connect(self.path)

    def read(self):
        return storage_connect(self.path, readonly=True)

    def storage_health(self):
        """Constant-time storage pressure indicators; never scan journal rows."""
        path = Path(self.path)
        sizes = {}
        for label, candidate in (
            ("database", path), ("wal", Path(str(path) + "-wal")),
            ("shared_memory", Path(str(path) + "-shm")),
        ):
            try:
                sizes[label + "_bytes"] = candidate.stat().st_size
            except OSError:
                sizes[label + "_bytes"] = 0
        total = sizes["database_bytes"] + sizes["wal_bytes"]
        try:
            disk = shutil.disk_usage(path.parent)
            free_bytes = disk.free
            used_ratio = disk.used / disk.total if disk.total else 1.0
        except OSError:
            disk = None
            free_bytes = None
            used_ratio = None
        critical = (
            free_bytes is not None
            and (free_bytes < 5 * 1024**3 or used_ratio >= 0.90)
        )
        return {
            **sizes, "total_mib": round(total / 1048576, 2),
            "filesystem_total_bytes": disk.total if disk else None,
            "filesystem_free_bytes": free_bytes,
            "filesystem_used_percent": round(used_ratio * 100, 2)
            if used_ratio is not None else None,
            "status": "CRITICAL_DISK_PRESSURE" if critical else
            "HIGH_STORAGE_PRESSURE" if total >= 2 * 1024**3 else "NORMAL",
            "note": "Existing history is preserved; new prediction evidence uses bounded compact rows",
        }

    @staticmethod
    def _compact_prediction(state, persisted):
        """Keep reproducible learning evidence without copying the live UI state."""
        market = persisted.get("market") or {}
        model = persisted.get("model") or {}
        features = model.get("candidate_features") or {}
        scanner = model.get("scanner") or {}
        analysis = model.get("analysis_24h") or {}
        coverage = {}
        for source, item in (model.get("coverage") or {}).items():
            coverage[source] = {
                key: item.get(key) for key in ("status", "reason", "raw_observation")
                if item.get(key) is not None
            }
        return {
            "schema": "compact-prediction-evidence-v1",
            "mode": persisted.get("mode"), "now": persisted.get("now"),
            "stale": bool(persisted.get("stale", True)),
            "direction": persisted.get("direction"), "scalp": persisted.get("scalp"),
            "market": {
                key: market.get(key) for key in (
                    "ticker", "opens_at", "closes_at", "strike", "mapping_verified",
                    "comparison_operator", "averaging_rule_verified", "observed_at", "quotes",
                    "fee_multiplier", "fee_type",
                ) if market.get(key) is not None
            },
            "reference": {
                key: (persisted.get("reference") or {}).get(key)
                for key in ("price", "observed_at", "source", "official")
                if (persisted.get("reference") or {}).get(key) is not None
            },
            "estimate": persisted.get("estimate") or {},
            "plans": persisted.get("plans") or {},
            "market_comparison": persisted.get("market_comparison") or {},
            "prediction_engine": {
                key: (persisted.get("prediction_engine") or {}).get(key)
                for key in ("updated_at", "version", "up", "down", "status")
                if (persisted.get("prediction_engine") or {}).get(key) is not None
            },
            "model": {
                "version": model.get("version"),
                "baseline_probability_up": model.get("baseline_probability_up"),
                # Storage: about 65% of the ~540 candidate values are null on every tick and were ~13 KB of each
                # ~31 KB row (~0.6 GB/day). Null values are omitted; every reader uses dict.get /
                # json_extract / json_type, for which an absent key and a JSON null are identical. Nothing
                # live reads this copy back, and earlier rows are never rewritten.
                "candidate_features": {
                    "values": {
                        name: value for name, value in (features.get("values") or {}).items()
                        if value is not None
                    },
                    "null_values_omitted": True,
                    "cutoff": features.get("cutoff"),
                },
                "analysis_24h": {"regime": analysis.get("regime")},
                "scalp_edges": model.get("scalp_edges") or {},
                "execution_assumptions": model.get("execution_assumptions") or {},
                "scanner": {
                    key: scanner.get(key) for key in (
                        "high_slippage_risk", "macro_blackout", "edge_reading_core"
                    ) if scanner.get(key) is not None
                },
                "coverage": coverage,
            },
            "advanced_intelligence": persisted.get("advanced_intelligence") or {},
        }

    def scalp_criteria(self, values=None):
        from .scalp_monitor import ScalpCriteria

        with self.read() if values is None else self.connect() as db:
            if values is not None:
                current = db.execute(
                    "SELECT payload FROM dashboard_settings WHERE name='scalp_criteria'"
                ).fetchone()
                merged = {**(json.loads(current[0]) if current else {}), **values}
                criteria = ScalpCriteria.from_mapping(merged)
                db.execute(
                    "INSERT OR REPLACE INTO dashboard_settings VALUES ('scalp_criteria',?)",
                    (json.dumps(criteria.to_dict(), allow_nan=False),),
                )
                return criteria
            row = db.execute(
                "SELECT payload FROM dashboard_settings WHERE name='scalp_criteria'"
            ).fetchone()
        return ScalpCriteria.from_mapping(json.loads(row[0]) if row else None)

    def step(self, state):
        now = timestamp(state["now"])
        market = state["market"]
        capture_learning = self._learning_sample_due(state)
        with self.connect() as db:
            strategy_paper.record_and_resolve(
                db, state, utcnow() if state["mode"] == "PUBLIC MARKET DATA" else now
            )

            for card in state.get("market_strip", []):
                try:
                    db.execute(
                        """INSERT OR IGNORE INTO multi_asset_openings
                        (mode,ticker,asset,opens_at,generated_at,data_cutoff,direction,
                         probability_up,status,payload) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (state["mode"], card["ticker"], card["asset"], card["opens_at"],
                         card["generated_at"], card["data_cutoff"], card["direction"],
                         card.get("up"), card["status"], json.dumps(card, allow_nan=False)),
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO settlement_queue(mode,ticker,closes_at) VALUES (?,?,?)",
                        (state["mode"], card["ticker"], card["closes_at"]),
                    )
                except (KeyError, ValueError, TypeError):
                    continue
            if capture_learning:
                prediction_engine.record(db, state, utcnow())
                scalp_paper.record(
                    db, state, utcnow() if state["mode"] == "PUBLIC MARKET DATA" else now
                )
                edge_scanner.record(
                    db, state, utcnow() if state["mode"] == "PUBLIC MARKET DATA" else now
                )
            pending = db.execute(
                "SELECT * FROM simulations WHERE status IN ('PENDING','AWAITING_ENTRY')"
            ).fetchall()
            for probe in pending:
                last = timestamp(probe["last_at"])
                deadline = timestamp(probe["deadline"])
                same = market and market["ticker"] == probe["ticker"] and not state["stale"]
                bid = None
                if same:
                    side_quote = market.get("quotes", {}).get(probe["side"], {})
                    if side_quote.get("bid_size", 0) >= 1:
                        bid = side_quote.get("bid")
                status, pnl = None, None
                if now < last:
                    status = "UNOBSERVED_CLOCK_RESET"
                elif now == last:
                    continue
                elif same and (
                    market.get("fee_type") not in {"quadratic", "quadratic_with_maker_fees"}
                    or market.get("fee_multiplier") != probe["multiplier"]
                ):
                    status = "UNOBSERVED_FEE_CHANGE"
                elif now > deadline:
                    status = "UNOBSERVED_TIME_LIMIT"
                elif (now - last).total_seconds() > 5 or not same or bid is None:
                    status = "UNOBSERVED_DATA_GAP"
                elif probe["status"] == "AWAITING_ENTRY":
                    if now < timestamp(probe["eligible_at"]):
                        db.execute(
                            "UPDATE simulations SET last_at=? WHERE id=?",
                            (now.isoformat(), probe["id"]),
                        )
                        continue
                    ask = side_quote.get("ask")
                    if ask is None or side_quote.get("ask_size", 0) < 1:
                        status = "UNOBSERVED_ENTRY_DEPTH"
                    elif (
                        ask + probe["slippage"] > probe["entry_cap"] or ask + probe["slippage"] >= 1
                    ):
                        status = "SIMULATED_NO_ENTRY_PRICE_MOVED"
                    elif (timestamp(market["closes_at"]) - now).total_seconds() < probe[
                        "holding_seconds"
                    ]:
                        status = "SIMULATED_NO_ENTRY_TIME"
                    else:
                        entry = ask + probe["slippage"]
                        entry_fee = fee(entry, probe["multiplier"])
                        exit_bid = max(0, bid - probe["slippage"])
                        pnl = exit_bid - entry - entry_fee - fee(exit_bid, probe["multiplier"])
                        stopped = pnl <= -probe["stop"]
                        db.execute(
                            """UPDATE simulations SET entry=?,entry_fee=?,execution_at=?,last_at=?,deadline=?,status=?,
                            exit_at=?,exit_bid=?,exit_fee=?,net_pnl=? WHERE id=?""",
                            (
                                entry,
                                entry_fee,
                                now.isoformat(),
                                now.isoformat(),
                                (now + timedelta(seconds=probe["holding_seconds"])).isoformat(),
                                "SIMULATED_STOP" if stopped else "PENDING",
                                now.isoformat() if stopped else None,
                                exit_bid if stopped else None,
                                fee(exit_bid, probe["multiplier"]) if stopped else None,
                                pnl if stopped else None,
                                probe["id"],
                            ),
                        )
                        continue
                else:
                    bid = max(0, number(bid, 0, 1) - probe["slippage"])
                    pnl = bid - probe["entry"] - probe["entry_fee"] - fee(bid, probe["multiplier"])
                    if now >= deadline:
                        status = "SIMULATED_TIMEOUT"
                    elif pnl <= -probe["stop"]:
                        status = "SIMULATED_STOP"
                    elif pnl >= probe["target"]:
                        status = "SIMULATED_TARGET"
                if status:
                    observed = not status.startswith(("UNOBSERVED", "SIMULATED_NO_ENTRY"))
                    db.execute(
                        """UPDATE simulations SET status=?,exit_at=?,exit_bid=?,exit_fee=?,net_pnl=?
                                  WHERE id=?""",
                        (
                            status,
                            now.isoformat(),
                            bid if observed else None,
                            fee(bid, probe["multiplier"]) if observed else None,
                            pnl if observed else None,
                            probe["id"],
                        ),
                    )
                else:
                    db.execute(
                        "UPDATE simulations SET last_at=?,last_bid=? WHERE id=?",
                        (now.isoformat(), bid, probe["id"]),
                    )
            if not market or not market.get("mapping_verified", True):
                return
            db.execute(
                "INSERT OR IGNORE INTO settlement_queue(mode,ticker,closes_at) VALUES (?,?,?)",
                (state["mode"], market["ticker"], market["closes_at"]),
            )
            if not capture_learning:
                return
            memory = self._minute_memory_payload(state)
            minute_start = now.replace(second=0, microsecond=0).isoformat()
            db.execute(
                """INSERT INTO intelligence_minute_memory
                (mode,ticker,minute_start,first_observed_at,last_observed_at,samples,
                 first_payload,last_payload) VALUES (?,?,?,?,?,1,?,?)
                ON CONFLICT(mode,ticker,minute_start) DO UPDATE SET
                  last_observed_at=excluded.last_observed_at,
                  samples=intelligence_minute_memory.samples+1,
                  last_payload=excluded.last_payload
                WHERE julianday(excluded.last_observed_at)>
                      julianday(intelligence_minute_memory.last_observed_at)""",
                (
                    state["mode"], market["ticker"], minute_start, state["now"],
                    state["now"], memory, memory,
                ),
            )
            e = state["estimate"]
            persisted = state
            coverage = state.get("model", {}).get("coverage", {})
            if coverage:
                summaries = {}
                for source, item in coverage.items():
                    observed = item.get("data", {}).get("observed_at")
                    archived = (
                        observed
                        and db.execute(
                            "SELECT 1 FROM feed_observations WHERE source=? AND timestamp=?",
                            (source, observed),
                        ).fetchone()
                    )
                    summaries[source] = (
                        {
                            "status": item.get("status"),
                            "reason": item.get("reason"),
                            "raw_observation": {"source": source, "timestamp": observed},
                        }
                        if archived
                        else item
                    )
                # Raw books/trade flow are stored once in feed_observations.
                # Existing historical payloads are never rewritten or removed.
                persisted = {**state, "model": {**state["model"], "coverage": summaries}}
            intelligence = state.get("model", {}).get("market_intelligence")
            if intelligence:
                compact_sources = {}
                for source, source_state in intelligence.get("sources", {}).items():
                    compact_sources[source] = {
                        **{k: v for k, v in source_state.items() if k != "windows"},
                        "window_quality": {
                            name: {k: v for k, v in details.items() if k != "features"}
                            for name, details in source_state.get("windows", {}).items()
                        },
                    }
                compact = {
                    k: v
                    for k, v in intelligence.items()
                    if k not in {"sources", "candidate_features", "feature_availability"}
                }
                compact.update(
                    sources=compact_sources,
                    feature_values_location="model.candidate_features.values; captured before outcome",
                )
                persisted = {
                    **persisted,
                    "model": {**persisted["model"], "market_intelligence": compact},
                }
            advanced = state.get("advanced_intelligence")
            if advanced:
                persisted = {
                    **persisted,
                    "advanced_intelligence": {
                        "status": advanced.get("status"),
                        "generated_at": advanced.get("generated_at"),
                        "primary_source": advanced.get("primary_source"),
                        "family_status": {
                            name: {k: family.get(k) for k in ("status", "as_of", "contributing")}
                            for name, family in advanced.get("families", {}).items()
                        },
                        "feature_values_location": "model.candidate_features.values; captured before outcome",
                        "validation": advanced.get("validation"),
                    },
                }
            persisted = self._compact_prediction(state, persisted)
            encoded = json.dumps(persisted, allow_nan=False, separators=(",", ":"))
            if len(encoded) > 65536:
                # Candidate values are required learning evidence. Optional
                # diagnostics are bounded first if a provider expands fields.
                persisted["model"]["coverage"] = {
                    source: {"status": item.get("status"), "reason": item.get("reason")}
                    for source, item in persisted["model"]["coverage"].items()
                }
                persisted["advanced_intelligence"] = {
                    "status": persisted["advanced_intelligence"].get("status"),
                    "generated_at": persisted["advanced_intelligence"].get("generated_at"),
                }
                encoded = json.dumps(persisted, allow_nan=False, separators=(",", ":"))
            if len(encoded) > 65536:
                raise ValueError("Compact prediction evidence exceeded 64 KiB")
            db.execute(
                """INSERT OR IGNORE INTO predictions
                (mode,ticker,timestamp,direction,scalp,probability_up,probability_down,payload)
                VALUES (?,?,?,?,?,?,?,?)""",
                (
                    state["mode"],
                    market["ticker"],
                    state["now"],
                    state["direction"],
                    state["scalp"],
                    e["settlement_up"],
                    e["settlement_down"],
                    encoded,
                ),
            )
            prediction = db.execute(
                "SELECT id FROM predictions WHERE mode=? AND ticker=? AND timestamp=?",
                (state["mode"], market["ticker"], state["now"]),
            ).fetchone()[0]
            if state["stale"]:
                return
            for side, plan in state["plans"].items():
                # One counterfactual probe per side/minute/settings, not a signal fill.
                recent = db.execute(
                    """SELECT started_at FROM simulations WHERE mode=? AND ticker=?
                    AND side=? AND target=? AND stop=?
                    AND COALESCE(holding_seconds,ROUND((julianday(deadline)-julianday(started_at))*86400))=?
                    AND manual_delay=? AND slippage=?
                    ORDER BY id DESC LIMIT 1""",
                    (
                        state["mode"],
                        market["ticker"],
                        side,
                        plan["net_target"],
                        plan["net_stop"],
                        plan["holding_seconds"],
                        plan.get("manual_delay", 0),
                        plan.get("slippage", 0),
                    ),
                ).fetchone()
                if recent and (now - timestamp(recent[0])).total_seconds() < 60:
                    continue
                if (
                    plan["holding_seconds"] + plan.get("manual_delay", 0)
                    > state["remaining_seconds"]
                    or plan["target_bid"] is None
                ):
                    continue
                quote = market["quotes"][side]
                if quote.get("ask_size", 0) < 1 or quote.get("bid_size", 0) < 1:
                    continue
                if plan.get("model_version"):
                    delay = plan.get("manual_delay", 0)
                    slipped_bid = max(0, quote["bid"] - plan["slippage"])
                    entry = plan["entry"] if delay == 0 else None
                    entry_fee = fee(entry, plan["multiplier"]) if entry is not None else None
                    net = (
                        slipped_bid - entry - entry_fee - fee(slipped_bid, plan["multiplier"])
                        if entry is not None
                        else None
                    )
                    stopped = net is not None and net <= -plan["net_stop"]
                    record = dict(
                        prediction_id=prediction,
                        mode=state["mode"],
                        ticker=market["ticker"],
                        side=side,
                        started_at=now.isoformat(),
                        last_at=now.isoformat(),
                        deadline=(
                            now + timedelta(seconds=delay + plan["holding_seconds"])
                        ).isoformat(),
                        multiplier=plan["multiplier"],
                        target=plan["net_target"],
                        stop=plan["net_stop"],
                        status="AWAITING_ENTRY"
                        if delay
                        else ("SIMULATED_STOP" if stopped else "PENDING"),
                        probability=plan["probability"],
                        eligible_at=(now + timedelta(seconds=delay)).isoformat(),
                        entry_cap=plan["entry"],
                        manual_delay=delay,
                        slippage=plan["slippage"],
                        holding_seconds=plan["holding_seconds"],
                        model_version=plan["model_version"],
                        call_at_prediction=state["scalp"],
                        entry=entry,
                        entry_fee=entry_fee,
                        execution_at=now.isoformat() if not delay else None,
                        exit_at=now.isoformat() if stopped else None,
                        exit_bid=slipped_bid if stopped else None,
                        exit_fee=fee(slipped_bid, plan["multiplier"]) if stopped else None,
                        net_pnl=net if stopped else None,
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO simulations ("
                        + ",".join(record)
                        + ") VALUES ("
                        + ",".join("?" for _ in record)
                        + ")",
                        list(record.values()),
                    )
                    continue
                pnl = (
                    quote["bid"]
                    - plan["entry"]
                    - plan["entry_fee"]
                    - fee(quote["bid"], plan["multiplier"])
                )
                immediate = pnl <= -plan["net_stop"]
                db.execute(
                    """INSERT OR IGNORE INTO simulations
                    (prediction_id,mode,ticker,side,started_at,last_at,deadline,entry,entry_fee,multiplier,
                     target,stop,last_bid,status,probability,exit_at,exit_bid,exit_fee,net_pnl)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        prediction,
                        state["mode"],
                        market["ticker"],
                        side,
                        now.isoformat(),
                        now.isoformat(),
                        (now + timedelta(seconds=plan["holding_seconds"])).isoformat(),
                        plan["entry"],
                        plan["entry_fee"],
                        plan["multiplier"],
                        plan["net_target"],
                        plan["net_stop"],
                        quote["bid"],
                        "SIMULATED_STOP" if immediate else "PENDING",
                        plan["probability"],
                        now.isoformat() if immediate else None,
                        quote["bid"] if immediate else None,
                        fee(quote["bid"], plan["multiplier"]) if immediate else None,
                        pnl if immediate else None,
                    ),
                )

    def strategy_performance(self, asof=None):
        """Paper-strategy summary, recomputed only when its inputs change.

        strategy_paper.performance rereads and re-aggregates every paper signal
        ever recorded; it ran on every prediction cycle and every /api/state
        request, so its cost grew without bound with the journal. Both paper
        tables are insert-only (UPDATE/DELETE abort via triggers) and
        forecast_outcomes is insert-only, so the result is fully determined by
        the newest row of each paper table, the official-outcome count and the
        calendar day of ``asof`` (used only for today's P&L). A cache hit returns
        an independent copy of exactly the value a full recomputation returns.
        """
        day = (timestamp(asof) if isinstance(asof, str) else asof or utcnow()).date()
        with self.read() as db:
            key = (
                db.execute("SELECT MAX(rowid) FROM strategy_paper_signals").fetchone()[0],
                db.execute("SELECT MAX(rowid) FROM strategy_paper_outcomes").fetchone()[0],
                db.execute(
                    "SELECT COUNT(*) FROM forecast_outcomes WHERE origin='official'"
                ).fetchone()[0],
                day,
            )
            with self._strategy_cache_lock:
                cached = self._strategy_cache
            if cached is not None and cached[0] == key:
                return deepcopy(cached[1])
            value = strategy_paper.performance(db, asof=asof)
        with self._strategy_cache_lock:
            self._strategy_cache = (key, deepcopy(value))
        return value

    def settle(self, ticker, yes_result, mode, observed_at=None):
        if yes_result not in {"yes", "no"}:
            return False
        origin = "official" if mode == "PUBLIC MARKET DATA" else "replay"
        seen = observed_at or utcnow().isoformat()
        with self.connect() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO forecast_outcomes VALUES (?,?,?,?)",
                (ticker, origin, seen, int(yes_result == "yes")),
            ).rowcount == 1
            db.execute(
                "UPDATE settlement_queue SET resolved=1 WHERE ticker=? AND mode=?", (ticker, mode)
            )
        after = 0
        while True:
            with self.read() as db:
                rows = db.execute(
                    "SELECT id,payload FROM predictions WHERE ticker=? AND mode=? AND id>? "
                    "AND (settlement_up IS NULL OR settlement_origin='legacy_unknown') ORDER BY id LIMIT 50",
                    (ticker, mode, after),
                ).fetchall()
            if not rows:
                break
            # Decode outside the writer lock. Preserve legacy mapping safeguards.
            updates = []
            for row in rows:
                try:
                    payload = json.loads(row["payload"])
                    market = payload["market"]
                    mapping_verified = market.get("mapping_verified", True)
                except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
                    # Preserve malformed legacy evidence unchanged. One bad
                    # payload must not prevent later, independently valid
                    # predictions for the same official contract from being
                    # reconciled and scored.
                    continue
                if mapping_verified is True:
                    updates.append((int(yes_result == "yes"), origin, seen, row["id"]))
            with self.connect() as db:
                db.executemany(
                    "UPDATE predictions SET settlement_up=?,settlement_origin=?,settled_at=? WHERE id=?",
                    updates,
                )
            after = rows[-1]["id"]
        if inserted:
            with self.connect() as db:
                db.execute(
                    "UPDATE multi_asset_openings SET outcome=?,settled_at=? WHERE mode=? AND ticker=?",
                    (int(yes_result == "yes"), seen, mode, ticker),
                )
            self._record_contract_review(ticker, origin, seen, int(yes_result == "yes"), mode)
        return inserted

    def _record_contract_review(self, ticker, origin, observed_at, outcome, mode):
        """One immutable, compact mistake review per independently settled contract."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT timestamp,up,version FROM btc_engine_predictions "
                "WHERE ticker=? AND mode=? ORDER BY timestamp",
                (ticker, mode),
            ).fetchall()
            if not rows:
                return

            def review(row):
                probability = float(row["up"])
                clipped = max(1e-12, min(1 - 1e-12, probability))
                return {
                    "timestamp": row["timestamp"],
                    "probability_up": probability,
                    "predicted_direction": "UP" if probability > 0.5 else "DOWN" if probability < 0.5 else "UNCLEAR",
                    "correct": (probability > 0.5) == bool(outcome) if probability != 0.5 else None,
                    "absolute_error": abs(probability - outcome),
                    "brier": (probability - outcome) ** 2,
                    "log_loss": -(outcome * math.log(clipped) + (1 - outcome) * math.log(1 - clipped)),
                    "model_version": row["version"],
                }

            payload = {
                "ticker": ticker,
                "official_outcome": "UP" if outcome else "DOWN",
                "opening": review(rows[0]),
                "latest_before_settlement": review(rows[-1]),
                "recorded_forecasts": len(rows),
                "lesson": "Errors are retained for chronological retraining; this review cannot update weights using the same contract or enable a trade signal.",
            }
            db.execute(
                "INSERT OR IGNORE INTO learning_contract_reviews VALUES (?,?,?,?,?)",
                (ticker, origin, observed_at, outcome, json.dumps(payload, allow_nan=False)),
            )

    def backfill_contract_reviews(self, limit=20):
        """Record bounded mistake reviews for already-settled timestamped forecasts.

        This never creates features, labels, predictions, fills, or model
        weights. It only summarizes forecast rows that were genuinely recorded
        before an existing official outcome.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Review backfill limit must be 1..100")
        with self.read() as db:
            rows = db.execute(
                """SELECT f.ticker,f.observed_at,f.outcome
                   FROM forecast_outcomes f
                   WHERE f.origin='official'
                   AND EXISTS (SELECT 1 FROM btc_engine_predictions p
                               WHERE p.ticker=f.ticker AND p.mode='PUBLIC MARKET DATA')
                   AND NOT EXISTS (SELECT 1 FROM learning_contract_reviews r
                                   WHERE r.ticker=f.ticker AND r.origin='official')
                   ORDER BY f.observed_at,f.ticker LIMIT ?""",
                (limit,),
            ).fetchall()
        for row in rows:
            self._record_contract_review(
                row["ticker"], "official", row["observed_at"], row["outcome"],
                "PUBLIC MARKET DATA",
            )
        return len(rows)

    def backfill_contract_summaries(self, limit=20):
        """Resume bounded derived summaries without scanning prediction blobs.

        Immutable forecasts and openings are never updated. A keyset cursor in
        ``dashboard_migrations`` keeps every maintenance pass restart-safe and
        bounded on multi-gigabyte live journals.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Contract summary backfill limit must be 1..100")
        with self.connect() as db:
            saved = db.execute(
                "SELECT value FROM dashboard_migrations WHERE name=?",
                (CONTRACT_SUMMARY_MIGRATION,),
            ).fetchone()
            if saved and saved[0] == "complete":
                return {"status": "COMPLETE", "processed": 0}
            try:
                cursor = json.loads(saved[0]) if saved else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                cursor = {}
            phase = cursor.get("phase", "predictions")
            mode, ticker = cursor.get("mode", ""), cursor.get("ticker", "")
            processed = 0
            while processed < limit:
                table = (
                    "btc_engine_predictions"
                    if phase == "predictions"
                    else "btc_engine_opening"
                )
                rows = db.execute(
                    f"""SELECT mode,ticker,MIN(closes_at) AS closes_at
                        FROM {table}
                        WHERE mode>? OR (mode=? AND ticker>?)
                        GROUP BY mode,ticker ORDER BY mode,ticker LIMIT ?""",
                    (mode, mode, ticker, limit - processed),
                ).fetchall()
                for row in rows:
                    if phase == "predictions":
                        revisions, latest_at, closes_at = db.execute(
                            """SELECT COUNT(*),MAX(timestamp),MIN(closes_at)
                               FROM btc_engine_predictions
                               WHERE mode=? AND ticker=?""",
                            (row["mode"], row["ticker"]),
                        ).fetchone()
                    else:
                        revisions, latest_at, closes_at = 0, None, row["closes_at"]
                    db.execute(
                        """INSERT OR IGNORE INTO btc_engine_contracts
                           (mode,ticker,closes_at,revisions,latest_at)
                           VALUES (?,?,?,?,?)""",
                        (row["mode"], row["ticker"], closes_at, revisions, latest_at),
                    )
                    mode, ticker = row["mode"], row["ticker"]
                    processed += 1
                if rows:
                    break
                if phase == "predictions":
                    phase, mode, ticker = "openings", "", ""
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO dashboard_migrations(name,value) VALUES (?,?)",
                    (CONTRACT_SUMMARY_MIGRATION, "complete"),
                )
                return {"status": "COMPLETE", "processed": processed}
            db.execute(
                "INSERT OR REPLACE INTO dashboard_migrations(name,value) VALUES (?,?)",
                (
                    CONTRACT_SUMMARY_MIGRATION,
                    json.dumps(
                        {"phase": phase, "mode": mode, "ticker": ticker},
                        separators=(",", ":"),
                    ),
                ),
            )
            return {
                "status": "IN_PROGRESS",
                "processed": processed,
                "phase": phase,
                "cursor": {"mode": mode, "ticker": ticker},
            }

    def record_feeds(self, coverage):
        high_water = {}
        with self.connect() as db:
            for name, feed in coverage.items():
                data = feed.get("data", {})
                if data.get("observed_at"):
                    stored = self._archive_feed_candles(db, name, feed, high_water)
                    db.execute(
                        "INSERT OR IGNORE INTO feed_observations VALUES (?,?,?)",
                        (name, data["observed_at"], json.dumps(stored, allow_nan=False)),
                    )
        self._feed_candle_high_water.update(high_water)  # only after the transaction committed

    def _archive_feed_candles(self, db, name, feed, high_water):
        """Return the row to store: the feed itself, or (when it carries a candle history) the feed with closed
        bars moved to feed_candles.  Anything unexpected stores the original feed unchanged."""
        data = feed.get("data") or {}
        bars = data.get("candles")
        if not isinstance(bars, list) or len(bars) <= CANDLE_INLINE_TAIL:
            return feed
        try:
            closed = [(int(bar["start"]), bar) for bar in bars[:-CANDLE_INLINE_TAIL]]
            first_inline = int(bars[-CANDLE_INLINE_TAIL]["start"])
        except (KeyError, TypeError, ValueError):
            return feed
        starts = [start for start, _ in closed]
        if any(b <= a for a, b in zip(starts, starts[1:])) or first_inline <= starts[-1]:
            return feed
        last = high_water.get(name, self._feed_candle_high_water.get(name))
        if last is None:
            row = db.execute("SELECT MAX(start) FROM feed_candles WHERE source=?", (name,)).fetchone()
            last = row[0] if row else None
        received = data.get("candle_received_at") or data["observed_at"]
        fresh = [
            (name, start, json.dumps(bar, allow_nan=False, separators=(",", ":")), received)
            for start, bar in closed
            if last is None or start > last
        ]
        if fresh:
            db.executemany("INSERT OR IGNORE INTO feed_candles VALUES (?,?,?,?)", fresh)
        high_water[name] = starts[-1] if last is None else max(last, starts[-1])
        return {
            **feed,
            "data": {
                **data,
                "candles": bars[-CANDLE_INLINE_TAIL:],
                "candles_archived": {
                    "table": "feed_candles",
                    "source": name,
                    "count": len(closed),
                    "first_start": starts[0],
                    "last_start": starts[-1],
                },
            },
        }

    def learning_readiness(self, asof=None):
        from .opening_models import dataset_coverage, opening_memo_identity
        from .prediction_engine import direction_label, recorded_opening_direction

        asof = asof or utcnow()
        cutoff = asof.isoformat()

        def opening_flags(payload, probability):
            try:
                value = json.loads(payload) if payload else None
            except (TypeError, ValueError):
                value = None
            if not isinstance(value, dict):
                value = {"up": probability}
            if "model_selection" in value and not isinstance(value["model_selection"], dict):
                value = {**value, "model_selection": {}}
            model = str(value.get("model") or "opening24h-zero-drift-final-average-v1")
            return recorded_opening_direction(value), model.startswith("opening24h-zero-drift")

        with self.read() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM forecast_outcomes WHERE origin='official' AND julianday(observed_at)<=julianday(?)",
                (cutoff,),
            ).fetchone()[0]
            reviews = db.execute("SELECT payload FROM learning_contract_reviews").fetchall()
            multi_rows = db.execute(
                "SELECT asset,probability_up,outcome FROM multi_asset_openings "
                "WHERE status='EXPERIMENTAL' AND probability_up IS NOT NULL AND outcome IS NOT NULL"
            ).fetchall()
            scope = opening_memo_identity(db)
            fields = "o.payload" if scope is None else "NULL AS payload"
            opening_rows = db.execute(
                f"""SELECT o.ticker,o.up,f.outcome,o.generated_at,{fields} FROM btc_engine_opening o
                JOIN forecast_outcomes f ON f.ticker=o.ticker AND f.origin='official'
                WHERE o.mode='PUBLIC MARKET DATA' AND o.up IS NOT NULL
                AND julianday(f.observed_at)<=julianday(?)
                ORDER BY o.generated_at""",
                (cutoff,),
            ).fetchall()
            derived = []
            for row in opening_rows:
                key = (scope, row["ticker"], row["generated_at"], row["up"])
                with self._opening_direction_lock:
                    flags = self._opening_direction_memo.get(key) if scope is not None else None
                if flags is None:
                    payload = row["payload"] if scope is None else db.execute(
                        "SELECT payload FROM btc_engine_opening WHERE mode='PUBLIC MARKET DATA' AND ticker=?",
                        (row["ticker"],),
                    ).fetchone()[0]
                    flags = opening_flags(payload, row["up"])
                    if scope is not None:
                        with self._opening_direction_lock:
                            if len(self._opening_direction_memo) < 200_000:
                                self._opening_direction_memo[key] = flags
                derived.append((*flags, row["up"], row["outcome"]))
            memory_row = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(samples),0),MAX(last_observed_at) "
                "FROM intelligence_minute_memory"
            ).fetchone()
            opening_coverage = dataset_coverage(db, asof)
        opening_mistakes = sum(
            json.loads(row[0]).get("opening", {}).get("correct") is False for row in reviews
        )
        multi_asset = {}
        for row in multi_rows:
            group = multi_asset.setdefault(row[0], {"settled_samples": 0, "brier": 0.0})
            group["settled_samples"] += 1
            group["brier"] += (row[1] - row[2]) ** 2
        for group in multi_asset.values():
            group["brier"] /= group["settled_samples"]
            group["status"] = "INSUFFICIENT_FOR_ASSET_MODEL_PROMOTION"
        opening_directional = [item for item in derived if item[0] in {"UP", "DOWN"}]
        opening_correct = sum(
            (item[0] == "UP") == bool(item[3]) for item in opening_directional
        )
        opening_accuracy = {
            "settled_probability_samples": len(opening_rows),
            "directional_samples": len(opening_directional),
            "correct": opening_correct,
            "accuracy": opening_correct / len(opening_directional)
            if opening_directional else None,
            "accuracy_interval": wilson(opening_correct, len(opening_directional))
            if opening_directional else None,
            "policy": "Past official outcomes only; current/future outcomes never enter a frozen opening",
        }
        # Evidence for the statistical-fallback quality guard. It must judge the
        # fallback on its own record only (never on a candidate model's calls),
        # and it must keep accumulating after the guard fires. Saved directions
        # become UNCLEAR once suppressed, so scoring them would freeze the guard
        # on stale evidence forever. The immutable recorded probability still
        # implies a direction, which is the fallback's genuine forecast.
        fallback_directional = [
            item for item in derived
            if item[1] and direction_label(item[2]) in {"UP", "DOWN"}
        ]
        fallback_correct = sum(
            (direction_label(item[2]) == "UP") == bool(item[3])
            for item in fallback_directional
        )
        fallback_accuracy = {
            "directional_samples": len(fallback_directional),
            "correct": fallback_correct,
            "accuracy": fallback_correct / len(fallback_directional)
            if fallback_directional else None,
            "accuracy_interval": wilson(fallback_correct, len(fallback_directional))
            if fallback_directional else None,
            "scope": "Statistical fallback openings only; probability-implied direction, including openings whose displayed call was withheld",
            "policy": "Past official outcomes only; current/future outcomes never enter a frozen opening",
        }
        return {
            "official_contracts": count,
            "official_featured_contracts": opening_coverage["eligible_frozen_openings"],
            "minimum_contracts": 170,
            "contract_reviews": len(reviews),
            "opening_mistakes_recorded": opening_mistakes,
            "dense_snapshot_interval_seconds": 1,
            "intelligence_memory": {
                "minute_records": memory_row[0],
                "second_level_samples": memory_row[1],
                "last_observed_at": memory_row[2],
                "policy": (
                    "Receipt-proven observations accumulate continuously; model weights "
                    "change only after official outcomes and chronological validation."
                ),
            },
            "multi_asset_opening_learning": multi_asset,
            "opening_forward_accuracy": opening_accuracy,
            "opening_fallback_forward_accuracy": fallback_accuracy,
            "opening_training_coverage": opening_coverage,
            "reason": (
                f"{count} official outcomes recorded; "
                f"{opening_coverage['eligible_frozen_openings']}/170 have receipt-proven frozen "
                "opening features and are eligible for the first shadow evaluation. "
                "Missing historical features are not reconstructed from later data. "
                "Minimum count is not evidence of skill."
            ),
        }

    DISPLAYABLE_OPENING_CONFIDENCE = {
        "CALIBRATED",
        "EXPERIMENTAL CALIBRATED CANDIDATE",
    }

    def verified_opening_scoreboard(self):
        """Verified live AI performance: immutable opening calls the dashboard
        actually showed as UP/DOWN, matched with official Kalshi settlements.

        A call counts only when its saved immutable record says UP or DOWN, its
        confidence status was explicitly displayable/calibrated, and its
        probability agrees with the side. WAIT/UNCLEAR, unsettled contracts,
        replay records, duplicates and invalid records are excluded and counted
        separately. Retrospective research predictions never enter.
        """
        with self.read() as db:
            rows = db.execute(
                """SELECT b.ticker,b.generated_at,b.up,b.payload,f.outcome
                FROM btc_engine_opening b
                LEFT JOIN forecast_outcomes f ON f.ticker=b.ticker AND f.origin='official'
                WHERE b.mode='PUBLIC MARKET DATA'
                ORDER BY b.generated_at,b.ticker"""
            ).fetchall()
        seen, correct, wrong = set(), 0, 0
        excluded = {"wait_or_no_call": 0, "unsettled": 0, "invalid": 0, "duplicate": 0}
        first = last = None
        for ticker, generated_at, up, payload, outcome in rows:
            if ticker in seen:
                excluded["duplicate"] += 1
                continue
            seen.add(ticker)
            try:
                saved = json.loads(payload) if payload else {}
            except (TypeError, ValueError):
                excluded["invalid"] += 1
                continue
            direction = saved.get("direction")
            status = (saved.get("confidence") or {}).get("status")
            if direction not in {"UP", "DOWN"} or status not in self.DISPLAYABLE_OPENING_CONFIDENCE:
                excluded["wait_or_no_call"] += 1
                continue
            if (
                type(up) not in (int, float)
                or not math.isfinite(up)
                or not 0 <= up <= 1
                or (direction == "UP") != (up >= 0.5)
            ):
                excluded["invalid"] += 1
                continue
            if outcome not in (0, 1):
                excluded["unsettled"] += 1
                continue
            if (direction == "UP") == bool(outcome):
                correct += 1
            else:
                wrong += 1
            first = first or generated_at
            last = generated_at
        total = correct + wrong
        return {
            "correct": correct,
            "wrong": wrong,
            "verified_calls": total,
            "accuracy": correct / total if total else None,
            "accuracy_interval_95": wilson(correct, total) if total else None,
            "excluded": excluded,
            "first_call_at": first,
            "last_call_at": last,
            "scope": "Immutable live opening calls shown as UP/DOWN, matched to official Kalshi settlements only",
        }

    def quick_learning_summary(self):
        """Bounded historical headline metrics from compact indexed tables."""
        with self.read() as db:
            cycle = db.execute(
                """SELECT COUNT(*) contracts,COALESCE(SUM(revisions),0) revisions
                FROM btc_engine_contracts WHERE mode='PUBLIC MARKET DATA'"""
            ).fetchone()
            settled = db.execute(
                "SELECT COUNT(*) FROM forecast_outcomes WHERE origin='official'"
            ).fetchone()[0]
            openings = db.execute(
                """SELECT b.up,b.payload,o.outcome FROM btc_engine_opening b
                JOIN forecast_outcomes o ON o.ticker=b.ticker AND o.origin='official'
                WHERE b.mode='PUBLIC MARKET DATA' AND b.up IS NOT NULL"""
            ).fetchall()
            memory = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(samples),0),MAX(last_observed_at) "
                "FROM intelligence_minute_memory"
            ).fetchone()
        from .prediction_engine import recorded_opening_direction, wilson_interval

        def saved_direction(row):
            try:
                value = json.loads(row[1]) if row[1] else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                value = {}
            value.setdefault("up", row[0])
            return recorded_opening_direction(value)

        directional = [row for row in openings if saved_direction(row) in {"UP", "DOWN"}]
        correct = sum(
            (saved_direction(row) == "UP") == bool(row[2]) for row in directional
        )
        total = len(directional)
        cohort_rows = []
        for row in openings:
            try:
                payload = json.loads(row[1]) if row[1] else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
            if payload.get("score_cohort") == "verified-opening-policy-v2":
                cohort_rows.append(row)
        cohort_directional = [
            row for row in cohort_rows if saved_direction(row) in {"UP", "DOWN"}
        ]
        cohort_correct = sum(
            (saved_direction(row) == "UP") == bool(row[2]) for row in cohort_directional
        )
        cohort_total = len(cohort_directional)
        return {
            "recorded_markets": cycle[0],
            "timestamped_prediction_revisions": cycle[1],
            "official_settlements": settled,
            "settled_opening_probability_samples": len(openings),
            "directional_opening_calls": total,
            "correct_directional_openings": correct,
            "incorrect_directional_openings": total - correct,
            "opening_directional_accuracy": correct / total if total else None,
            "opening_accuracy_interval": wilson_interval(correct, total),
            "directional_coverage": total / len(openings) if openings else None,
            "wait_openings": len(openings) - total,
            "unclear_openings": len(openings) - total,
            "current_policy": {
                "cohort": "verified-opening-policy-v2",
                "settled_openings": len(cohort_rows),
                "directional_opening_calls": cohort_total,
                "correct_directional_openings": cohort_correct,
                "incorrect_directional_openings": cohort_total - cohort_correct,
                "wait_openings": len(cohort_rows) - cohort_total,
                "directional_accuracy": cohort_correct / cohort_total
                if cohort_total
                else None,
                "accuracy_interval": wilson_interval(cohort_correct, cohort_total),
                "directional_coverage": cohort_total / len(cohort_rows)
                if cohort_rows
                else None,
                "historical_rows_rewritten": False,
            },
            "minute_memory_records": memory[0],
            "second_level_samples": memory[1],
            "last_learning_observation": memory[2],
            "status": "DESCRIPTIVE_ONLY_EDGE_UNVERIFIED",
            "note": "Official outcomes and immutable opening records only. The current-policy cohort starts with forecasts generated by that policy; lifetime history is preserved. Accuracy is descriptive, not a profitability claim.",
        }

    def opening_inputs(self, opened):
        with self.read() as db:
            rows = db.execute(
                "SELECT source,payload,first_received_at FROM btc_candles WHERE start+60<=? AND julianday(first_received_at)<=julianday(?) AND source LIKE 'Coinbase%' ORDER BY start DESC LIMIT 1500",
                (int(opened.timestamp()), opened.isoformat()),
            ).fetchall()
        unique = {}
        for row in rows:
            bar = json.loads(row[1])
            unique.setdefault(int(bar["start"]), bar)
        return {
            "candles": list(unique.values()),
            "source": "Coinbase frozen journal history",
            "received_at": max((r[2] for r in rows), default=opened.isoformat()),
        }

    OPENING_QUOTE_WINDOW_SECONDS = 120
    OPENING_PREOPEN_QUOTE_SECONDS = 60

    @classmethod
    def _safe_quote_quality(cls, *args):
        """Diagnostics must never stop a quote the recorder would have kept."""
        try:
            return cls._quote_quality(*args)
        except Exception as exc:  # pragma: no cover - defensive
            return {"quote_quality_error": type(exc).__name__}

    @staticmethod
    def _quote_quality(market, up, down, up_ask, down_ask):
        """Explicit evidence for research (Phase 5); never infers a missing side.

        executable: the market status is open/active and the ask is strictly
        inside (0, 1). Sizes are proven only when the source reported them
        (order book / stream); listing quotes carry no depth and are labelled
        SIZE_UNKNOWN rather than treated as proven liquidity.
        """
        from .edge_scanner import quantity_fee

        def size(side):
            value = side.get("ask_size")
            return float(value) if type(value) in (int, float) and math.isfinite(value) and value > 0 else None

        tradable = str(market.get("status", "")).lower() in {"open", "active"}
        up_size, down_size = size(up), size(down)
        multiplier = market.get("fee_multiplier")
        fees = {}
        for name, ask in (("up", up_ask), ("down", down_ask)):
            try:
                fees[name] = quantity_fee(ask, 1, multiplier)
            except (TypeError, ValueError):
                fees[name] = None
        bid = up.get("bid")
        return {
            "quote_quality_version": 1,
            "market_status": market.get("status"),
            "quote_source": "DEPTH_REPORTED" if (up_size or down_size) else "LISTING_SIZE_UNKNOWN",
            "executable": {
                "up": tradable and 0 < up_ask < 1,
                "down": tradable and 0 < down_ask < 1,
            },
            "ask_size_proven": {"up": up_size, "down": down_size},
            "up_spread": (round(up_ask - bid, 6)
                          if type(bid) in (int, float) and 0 <= bid <= up_ask else None),
            "taker_fee_one_contract": fees,
            "fee_multiplier_recorded": type(multiplier) in (int, float),
            "observed_not_inferred": True,
        }

    def record_opening_quote(self, market, mode, now):
        """Append one executable Kalshi quote observed early in a contract.

        Only quotes received during the first two minutes after the opening
        are kept, with their own receipt/event times and the fee schedule, so
        later research can price opening calls without guessing. Quotes older
        than 5 s at receipt, inconsistent books or missing asks are skipped,
        never zero-filled. Rows are append-only.
        """
        try:
            opened = timestamp(market["opens_at"])
            observed = timestamp(market["observed_at"])
            seconds = (observed - opened).total_seconds()
            # From 60 s before the opening (the next contract is already listed)
            # through two minutes after it.
            if not -self.OPENING_PREOPEN_QUOTE_SECONDS <= seconds <= self.OPENING_QUOTE_WINDOW_SECONDS:
                return False
            if not 0 <= (now - observed).total_seconds() <= 5:
                return False
            quotes = market["quotes"]
            up, down = quotes["up"], quotes["down"]
            up_ask, down_ask = float(up["ask"]), float(down["ask"])
            if not (0 < up_ask < 1 and 0 < down_ask < 1):
                return False
            row = (
                mode, market["ticker"], observed.isoformat(), opened.isoformat(), seconds,
                up.get("bid"), up_ask, down.get("bid"), down_ask,
                up.get("ask_size"), down.get("ask_size"),
                market.get("fee_multiplier"), market.get("fee_type"),
                market.get("quote_event_time"),
                json.dumps({"quotes": quotes, "received_at": observed.isoformat(),
                            "recorded_at": now.isoformat(),
                            **self._safe_quote_quality(market, up, down, up_ask, down_ask)},
                           allow_nan=False),
            )
        except (KeyError, ValueError, TypeError, AttributeError):
            return False
        with self.connect() as db:
            return db.execute(
                "INSERT OR IGNORE INTO opening_quote_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                row,
            ).rowcount == 1

    def opening_snapshot(self, ticker, mode):
        with self.read() as db:
            row = db.execute(
                "SELECT payload FROM opening_input_snapshots WHERE mode=? AND ticker=?",
                (mode, ticker),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def freeze_opening_snapshot(
        self, market, mode, history, reference_points, reference_source, captured_at, finalized
    ):
        """Persist one receipt-proven snapshot at/after open; never rewrite it."""
        opened = timestamp(market["opens_at"])
        if captured_at < opened:
            raise ValueError("Opening snapshot cannot be persisted before contract start")
        if not finalized:
            raise ValueError("Only final immutable opening snapshots may be persisted")
        points = [
            [when.isoformat(), price]
            for when, price in reference_points
            if when < opened
        ]
        cutoff_candidates = [timestamp(history["received_at"])] if history.get("received_at") else []
        cutoff_candidates.extend(timestamp(point[0]) for point in points)
        cutoff_candidates = [value for value in cutoff_candidates if value < opened]
        payload = {
            "ticker": market["ticker"],
            "opens_at": opened.isoformat(),
            "captured_at": captured_at.isoformat(),
            "data_cutoff": opened.isoformat(),
            "input_data_cutoff": max(cutoff_candidates).isoformat()
            if cutoff_candidates else None,
            "history": history,
            "reference_points": points,
            "reference_source": reference_source,
            "finalized": bool(finalized),
            "future_data_excluded": True,
            "contract_rule_snapshot": market.get("contract_rule_snapshot", {
                "rule_status": "UNAVAILABLE_AT_OPEN"
            }),
        }
        with self.connect() as db:
            existing = db.execute(
                "SELECT finalized,payload FROM opening_input_snapshots WHERE mode=? AND ticker=?",
                (mode, market["ticker"]),
            ).fetchone()
            if existing:
                return json.loads(existing[1])
            db.execute(
                """INSERT INTO opening_input_snapshots
                   (mode,ticker,opens_at,captured_at,finalized,payload)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(mode,ticker) DO NOTHING""",
                (mode, market["ticker"], opened.isoformat(), captured_at.isoformat(),
                 int(bool(finalized)), json.dumps(payload, allow_nan=False)),
            )
            saved = db.execute(
                "SELECT payload FROM opening_input_snapshots WHERE mode=? AND ticker=?",
                (mode, market["ticker"]),
            ).fetchone()
        return json.loads(saved[0])

    # A recovered receipt is trusted only if it was written to the journal
    # promptly after it was received: a row persisted long after its receipt
    # time cannot prove it was available before the opening.
    PREOPEN_PERSIST_SLACK_SECONDS = 10
    PREOPEN_REFERENCE_WINDOW_SECONDS = 65

    def record_preopen_references(self, ticks, mode, persisted_at):
        """Append pre-opening BTC reference receipts (source, receipt time, price)."""
        rows = []
        for source, received, price, opens_at in ticks:
            if not (type(price) in (int, float) and math.isfinite(price) and price > 0):
                continue
            if received > opens_at or (opens_at - received).total_seconds() > 70:
                continue
            rows.append((mode, source, received.isoformat(), float(price), opens_at.isoformat(),
                         persisted_at.isoformat()))
        if not rows:
            return 0
        with self.connect() as db:
            return db.executemany(
                "INSERT OR IGNORE INTO preopen_reference_ticks VALUES (?,?,?,?,?,?)", rows
            ).rowcount

    def preopen_reference_points(self, opened, mode):
        """Receipt-proven pre-opening reference points for crash recovery.

        Same selection as LiveEstimator.opening_points (latest receipt, then
        most points, within 65 s before the opening). A row is rejected when
        its receipt is after the opening, outside the window, or it was
        persisted more than PREOPEN_PERSIST_SLACK_SECONDS after its receipt.
        Returns ([(received_at, price), ...], source, diagnostics).
        """
        start = opened - timedelta(seconds=self.PREOPEN_REFERENCE_WINDOW_SECONDS)
        by_source, rejected = {}, {}
        with self.read() as db:
            tables = {n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "preopen_reference_ticks" not in tables:
                return [], None, {"status": "TABLE_ABSENT"}
            found = db.execute(
                "SELECT source,received_at,price,persisted_at FROM preopen_reference_ticks "
                "WHERE mode=? AND opens_at=? ORDER BY received_at",
                (mode, opened.isoformat()),
            ).fetchall()
        for source, received_at, price, persisted_at in found:
            try:
                received, persisted = timestamp(received_at), timestamp(persisted_at)
                value = float(price)
            except (TypeError, ValueError, AttributeError, OverflowError):
                rejected["UNPARSEABLE"] = rejected.get("UNPARSEABLE", 0) + 1
                continue
            if received > opened:
                reason = "RECEIVED_AFTER_OPENING"
            elif received < start:
                reason = "OUTSIDE_65S_WINDOW"
            elif (persisted - received).total_seconds() > self.PREOPEN_PERSIST_SLACK_SECONDS:
                reason = "PERSISTED_TOO_LATE_TO_PROVE_AVAILABILITY"
            elif not (math.isfinite(value) and value > 0):
                reason = "INVALID_PRICE"
            else:
                by_source.setdefault(source, []).append((received, value))
                continue
            rejected[reason] = rejected.get(reason, 0) + 1
        diagnostics = {"status": "RECOVERED" if by_source else "NO_VERIFIABLE_RECEIPTS",
                       "rows": len(found), "rejected": rejected}
        if not by_source:
            return [], None, diagnostics
        source, points = max(by_source.items(), key=lambda item: (item[1][-1][0], len(item[1])))
        diagnostics.update(source=source, points=len(points), latest_received_at=points[-1][0].isoformat())
        return points, source, diagnostics

    def recent_openings(self, mode, limit=12):
        """Most recent immutable opening payloads, oldest first (read only)."""
        with self.read() as db:
            rows = db.execute(
                "SELECT payload FROM btc_engine_opening WHERE mode=? ORDER BY cutoff DESC LIMIT ?",
                (mode, int(limit)),
            ).fetchall()
        out = []
        for (payload,) in reversed(rows):
            try:
                out.append(json.loads(payload))
            except (TypeError, ValueError):
                continue
        return out

    def opening_record(self, ticker, mode, candidate=None, wall_now=None):
        with self.read() if candidate is None else self.connect() as db:
            if candidate is not None:
                prediction_engine.save_opening(db, mode, candidate, wall_now or utcnow())
            return prediction_engine.get_opening(db, ticker, mode)

    def engine_prior(self, ticker, mode):
        with self.read() as db:
            return prediction_engine.prior(db, ticker, mode)

    def recent_states(self):
        with self.read() as db:
            rows = db.execute(
                "SELECT mode,timestamp,json_extract(payload,'$.reference'),"
                "json_extract(payload,'$.market'),json_extract(payload,'$.model.version'),"
                "json_extract(payload,'$.estimate') FROM predictions "
                "ORDER BY id DESC LIMIT 1200"
            ).fetchall()
        return [
            dict(
                mode="PUBLIC MARKET DATA",
                now=row[1],
                reference=json.loads(row[2]) if row[2] else {},
                market=json.loads(row[3]) if row[3] else None,
                model={"version": row[4]},
                estimate=json.loads(row[5]) if row[5] else {},
            )
            for row in reversed(rows)
            if row[0] == "PUBLIC MARKET DATA"
        ]

    def performance(self):
        with self.read() as db:
            research = metrics(db)
            engine_metrics = prediction_engine.performance(db, utcnow())
            rows = db.execute(
                """SELECT mode,ticker,direction,probability_up,settlement_up,COALESCE(json_extract(payload,'$.model.version'),'uploaded-scenarios') version
                FROM predictions WHERE direction IN ('UP','DOWN')
                AND probability_up IS NOT NULL AND settlement_up IS NOT NULL
                ORDER BY timestamp,id"""
            ).fetchall()
        unique = {}
        for row in rows:
            unique.setdefault((row["mode"], row["ticker"]), row)
        result = {}
        for mode in ("PUBLIC MARKET DATA", "REPLAY / SIMULATED"):
            samples = [r for (m, _), r in unique.items() if m == mode]
            correct = sum((r["direction"] == "UP") == bool(r["settlement_up"]) for r in samples)
            result[mode] = dict(
                contracts=len(samples),
                correct=correct,
                accuracy_sampling_interval=wilson(correct, len(samples)) if samples else None,
                accuracy=correct / len(samples) if samples else None,
                brier_score=sum((r["probability_up"] - r["settlement_up"]) ** 2 for r in samples)
                / len(samples)
                if samples
                else None,
            )
        by_model = {}
        unique_model = {}
        for row in rows:
            unique_model.setdefault((row["mode"], row["version"], row["ticker"]), row)
        for (mode, version, _), row in unique_model.items():
            group = by_model.setdefault(
                mode + " / " + version, {"contracts": 0, "correct": 0, "brier_score": 0}
            )
            group["contracts"] += 1
            group["correct"] += int((row["direction"] == "UP") == bool(row["settlement_up"]))
            group["brier_score"] += (row["probability_up"] - row["settlement_up"]) ** 2
        for group in by_model.values():
            group["accuracy"] = group["correct"] / group["contracts"]
            group["brier_score"] /= group["contracts"]
            group["accuracy_interval"] = wilson(group["correct"], group["contracts"])
        research["settlement_by_model_and_mode"] = by_model
        return {
            "research": research,
            "prediction_engine": engine_metrics,
            "accuracy_goal": 0.9,
            "validated": False,
            "by_mode": result,
            "method": "First supported directional prediction per settled contract; "
            "UNCLEAR excluded. Replay is synthetic, never live validation. "
            "90% is a measurement goal, not an accuracy claim.",
        }

    def history(self):
        with self.read() as db:
            predictions = [
                dict(row)
                for row in db.execute(
                    "SELECT id,mode,ticker,timestamp,direction,scalp,probability_up,probability_down,settlement_up FROM predictions ORDER BY id DESC LIMIT 200"
                )
            ]
            simulations = [
                dict(row)
                for row in db.execute("SELECT * FROM simulations ORDER BY id DESC LIMIT 200")
            ]
        return {
            "performance": self.performance(),
            "predictions": predictions,
            "simulations": simulations,
            "notice": "COUNTERFACTUAL one-contract probes only — never real fills or trades. "
            "Polling can miss intrapoll barriers; unknown gaps are excluded, not wins.",
        }

    def history_page(self, *, before_id=0, limit=20):
        """Indexed bounded records only. Research scans are a separate opt-in job."""
        limit = max(1, min(int(limit), 100))
        before_id = max(0, int(before_id))
        with self.read() as db:
            rows = db.execute(
                "SELECT id,mode,ticker,timestamp,direction,scalp,probability_up,probability_down,settlement_up "
                "FROM predictions WHERE id<? ORDER BY id DESC LIMIT ?",
                (before_id or 9223372036854775807, limit + 1),
            ).fetchall()
            predictions = [dict(row) for row in rows[:limit]]
            ids = [row["id"] for row in predictions]
            simulations = (
                [
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM simulations WHERE prediction_id IN ("
                        + ",".join("?" for _ in ids)
                        + ") ORDER BY id DESC LIMIT ?",
                        (*ids, limit * 2),
                    )
                ]
                if ids
                else []
            )
        return {
            "predictions": predictions,
            "simulations": simulations,
            "pagination": {
                "limit": limit,
                "before_id": before_id,
                "has_more": len(rows) > limit,
                "next_before_id": predictions[-1]["id"] if len(rows) > limit else None,
            },
            "notice": "COUNTERFACTUAL probes are simulated, never actual fills. History loads only on request.",
        }

    def market_history_page(
        self, *, before_close=None, before_ticker=None, limit=20, now=None
    ):
        """Page distinct public BTC markets and score only immutable opening forecasts."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Market history page size must be 1..100")
        if (before_close is None) != (before_ticker is None):
            raise ValueError("Market history cursor requires both close time and ticker")
        if before_ticker is not None:
            if not re.fullmatch(r"KXBTC15M-[A-Za-z0-9_-]{1,100}", before_ticker):
                raise ValueError("Invalid market history ticker cursor")
            if before_close:
                timestamp(before_close)

        now = now or utcnow()
        market_keys = """
            WITH market_keys AS (
                SELECT ticker,MAX(closes_at) AS closes_at
                FROM (
                    SELECT ticker,closes_at FROM btc_engine_contracts
                    WHERE mode='PUBLIC MARKET DATA' AND ticker GLOB 'KXBTC15M-*'
                    UNION ALL
                    SELECT ticker,closes_at FROM btc_engine_opening
                    WHERE mode='PUBLIC MARKET DATA' AND ticker GLOB 'KXBTC15M-*'
                    UNION ALL
                    SELECT ticker,NULL FROM forecast_outcomes
                    WHERE origin='official' AND ticker GLOB 'KXBTC15M-*'
                )
                GROUP BY ticker
            )
        """

        def load_record(row, *, summary_only=False):
            closes_at = row["closes_at"]
            closed = None
            if closes_at:
                try:
                    closed = timestamp(closes_at)
                except (TypeError, ValueError):
                    closes_at = None

            outcome = row["outcome"]
            outcome_verified = type(outcome) is int and outcome in (0, 1)
            settled_at = row["observed_at"]
            if outcome_verified:
                try:
                    settled = timestamp(settled_at)
                    outcome_verified = settled <= now and (closed is None or closed <= settled)
                except (TypeError, ValueError):
                    outcome_verified = False

            opening = {}
            try:
                if row["opening_payload"]:
                    opening = json.loads(row["opening_payload"])
            except (TypeError, ValueError, json.JSONDecodeError):
                opening = {}
            probability = row["up"]
            opened_at = None
            try:
                opened_at = timestamp(opening["opens_at"]).isoformat()
            except (KeyError, TypeError, ValueError):
                pass
            opening_verified = (
                type(probability) in (int, float)
                and math.isfinite(probability)
                and 0 <= probability <= 1
            )
            if opening_verified:
                try:
                    opened = timestamp(opening["opens_at"])
                    generated = timestamp(row["generated_at"])
                    cutoff = timestamp(row["cutoff"])
                    opening_close = timestamp(row["opening_closes_at"])
                    if (
                        opening.get("ticker") != row["ticker"]
                        or opening.get("up") != probability
                        or opening.get("generated_at") != row["generated_at"]
                        or opening.get("closes_at") != row["opening_closes_at"]
                        or closed is None
                        or opening_close != closed
                        or cutoff != opened
                        or not opened <= generated < closed
                        or (outcome_verified and closed > timestamp(settled_at))
                    ):
                        opening_verified = False
                except (KeyError, TypeError, ValueError):
                    opening_verified = False

            direction = (
                prediction_engine.recorded_opening_direction(opening)
                if opening_verified
                else "UNCLEAR"
            )
            final_outcome = (
                "UP" if outcome == 1 else "DOWN"
            ) if outcome_verified else None
            paired = opening_verified and outcome_verified
            correct = (
                (direction == final_outcome)
                if paired and direction in {"UP", "DOWN"}
                else None
            )
            completed = outcome_verified or (closed is not None and closed <= now)
            if summary_only:
                return (
                    completed,
                    # exact parity with the full record: opening_status is "RECORDED" when verified OR when the
                    # stored status already says RECORDED
                    opening_verified or row["opening_status"] == "RECORDED",
                    outcome_verified,
                    paired,
                    correct is True,
                    correct is False,
                )
            status = (
                "VERIFIED_RESULT"
                if outcome_verified
                else "CLOSED_UNVERIFIED"
                if closed is not None and closed <= now
                else "OPEN"
                if closed is not None
                else "INCOMPLETE"
            )
            selection = opening.get("model_selection")
            model_version = (
                opening.get("model_version")
                or opening.get("model")
                or (
                    selection.get("model_id")
                    if isinstance(selection, dict)
                    else None
                )
            ) if opening_verified else None
            return {
                "ticker": row["ticker"],
                "opening_at": opened_at,
                "closing_at": closed.isoformat() if closed else None,
                "opening_probability_up": probability if opening_verified else None,
                "opening_probability_down": 1 - probability if opening_verified else None,
                "opening_direction": direction if opening_verified else None,
                "opening_status": (
                    "RECORDED" if opening_verified else row["opening_status"] or "MISSING"
                ),
                "model_version": model_version,
                "final_outcome": final_outcome,
                "settled_at": settled_at if outcome_verified else None,
                "outcome_status": "VERIFIED_OFFICIAL" if outcome_verified else "UNVERIFIED",
                "prediction_outcome_pair_verified": paired,
                "correct": correct,
                "status": status,
                "completed": completed,
            }

        record_query = market_keys + """
            SELECT k.ticker,k.closes_at,b.generated_at,b.cutoff,b.closes_at AS opening_closes_at,
                b.up,b.status AS opening_status,b.payload AS opening_payload,
                o.observed_at,o.outcome
            FROM market_keys k
            LEFT JOIN btc_engine_opening b
                ON b.mode='PUBLIC MARKET DATA' AND b.ticker=k.ticker
            LEFT JOIN forecast_outcomes o
                ON o.ticker=k.ticker AND o.origin='official'
        """
        with self.read() as db:
            observed_markets = 0
            completed_markets = 0
            opening_forecasts = 0
            verified_outcomes = 0
            verified_predictions = 0
            correct = 0
            incorrect = 0
            for raw in db.execute(record_query):
                (
                    completed,
                    opening_verified,
                    outcome_verified,
                    paired,
                    is_correct,
                    is_incorrect,
                ) = load_record(raw, summary_only=True)
                observed_markets += 1
                completed_markets += completed
                opening_forecasts += opening_verified
                verified_outcomes += outcome_verified
                if paired:
                    verified_predictions += 1
                    correct += is_correct
                    incorrect += is_incorrect
            directional = correct + incorrect
            from .opening_models import dataset_coverage

            training_coverage = dataset_coverage(db, asof=now)

            cursor_clause = ""
            cursor_params = []
            if before_close is not None:
                if before_close == "":
                    cursor_clause = "WHERE k.closes_at IS NULL AND k.ticker<?"
                    cursor_params.append(before_ticker)
                else:
                    cursor_clause = (
                        "WHERE (k.closes_at IS NULL OR k.closes_at<? "
                        "OR (k.closes_at=? AND k.ticker<?))"
                    )
                    cursor_params.extend((before_close, before_close, before_ticker))
            page_rows = db.execute(
                market_keys
                + """
                    SELECT k.ticker,k.closes_at,b.generated_at,b.cutoff,
                        b.closes_at AS opening_closes_at,b.up,b.status AS opening_status,
                        b.payload AS opening_payload,o.observed_at,o.outcome
                    FROM market_keys k
                    LEFT JOIN btc_engine_opening b
                        ON b.mode='PUBLIC MARKET DATA' AND b.ticker=k.ticker
                    LEFT JOIN forecast_outcomes o
                        ON o.ticker=k.ticker AND o.origin='official'
                    """
                + cursor_clause
                + " ORDER BY (k.closes_at IS NULL),k.closes_at DESC,k.ticker DESC LIMIT ?",
                (*cursor_params, limit + 1),
            ).fetchall()

        has_more = len(page_rows) > limit
        page = [load_record(row) for row in page_rows[:limit]]
        last = page[-1] if page and has_more else None
        summary = {
            "observed_markets": observed_markets,
            "completed_markets": completed_markets,
            "opening_forecasts": opening_forecasts,
            "verified_outcomes": verified_outcomes,
            "verified_predictions": verified_predictions,
            "correct_predictions": correct,
            "incorrect_predictions": incorrect,
            "neutral_predictions": verified_predictions - directional,
            "accuracy": correct / directional if directional else None,
            "accuracy_samples": directional,
            "opening_model_eligible_pairs": training_coverage[
                "eligible_frozen_openings"
            ],
            "promotion_threshold": training_coverage[
                "minimum_for_first_shadow_evaluation"
            ],
        }
        return {
            "markets": page,
            "summary": summary,
            "pagination": {
                "limit": limit,
                "before_close": before_close,
                "before_ticker": before_ticker,
                "has_more": has_more,
                "next_before_close": last["closing_at"] if last else None,
                "next_before_ticker": last["ticker"] if last else None,
            },
            "notice": (
                "Historical rows use immutable opening records and official outcomes only. "
                "Neutral predictions are excluded from directional accuracy; incomplete "
                "records are not scored."
            ),
        }

    def seed_settlement_queue(self):
        """One-time bounded legacy migration in the maintenance worker, never live polling."""
        with self.read() as db:
            done = db.execute(
                "SELECT value FROM dashboard_migrations WHERE name='settlement_queue_v1'"
            ).fetchone()
            if done and done[0] == "done":
                return
            # Only one payload per contract is needed, even with millions of revisions.
            rows = db.execute(
                "SELECT mode,ticker,MIN(id) id FROM predictions GROUP BY mode,ticker"
            ).fetchall()
        for start in range(0, len(rows), 50):
            batch = []
            with self.read() as db:
                for row in rows[start : start + 50]:
                    raw = db.execute(
                        "SELECT payload FROM predictions WHERE id=?", (row["id"],)
                    ).fetchone()
                    try:
                        close = json.loads(raw[0])["market"]["closes_at"]
                        timestamp(close)
                        origin = "official" if row["mode"] == "PUBLIC MARKET DATA" else "replay"
                        resolved = (
                            db.execute(
                                "SELECT 1 FROM forecast_outcomes WHERE ticker=? AND origin=?",
                                (row["ticker"], origin),
                            ).fetchone()
                            is not None
                        )
                        batch.append((row["mode"], row["ticker"], close, int(resolved)))
                    except (KeyError, ValueError, TypeError, AttributeError):
                        continue
            with self.connect() as db:
                db.executemany(
                    "INSERT OR IGNORE INTO settlement_queue(mode,ticker,closes_at,resolved) VALUES (?,?,?,?)",
                    batch,
                )
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO dashboard_migrations VALUES ('settlement_queue_v1','done')"
            )

    def due_settlements(self, now, limit=3):
        with self.read() as db:
            return [
                row[0]
                for row in db.execute(
                    "SELECT ticker FROM settlement_queue WHERE mode='PUBLIC MARKET DATA' AND resolved=0 "
                    "AND closes_at<=? ORDER BY COALESCE(last_attempt,''),closes_at LIMIT ?",
                    (now.isoformat(), limit),
                )
            ]

    def mark_settlement_attempt(self, ticker, now):
        with self.connect() as db:
            db.execute(
                "UPDATE settlement_queue SET last_attempt=? WHERE mode='PUBLIC MARKET DATA' AND ticker=?",
                (now.isoformat(), ticker),
            )


def expand_feed_candles(db, feed):
    """Rebuild the full candle list of a stored feed_observations payload (dict).  Rows written before the
    archive existed already hold the full list and are returned unchanged."""
    data = feed.get("data") or {}
    ref = data.get("candles_archived")
    if not ref:
        return list(data.get("candles") or [])
    rows = db.execute(
        "SELECT payload FROM feed_candles WHERE source=? AND start>=? AND start<=? ORDER BY start",
        (ref["source"], ref["first_start"], ref["last_start"]),
    ).fetchall()
    if len(rows) != ref["count"]:
        raise ValueError(f"feed_candles has {len(rows)} bars for {ref['source']}, expected {ref['count']}")
    return [json.loads(payload) for (payload,) in rows] + list(data.get("candles") or [])
