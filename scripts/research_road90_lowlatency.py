"""Persistent low-latency inference worker core (R90-235). DEVELOPMENT ONLY. Research records only; no orders, no alerts.

Design:
  * FAST PATH (every tick, pure Python, no model): top-of-book features for BOTH sides (YES ask and NO ask = 1 - YES bid),
    short-window moves over 5 s, and latency timestamps. It never waits for a model.
  * SLOW PATH: each forecaster runs in its own single-thread executor. A forecaster still busy with an earlier tick is
    skipped for this tick (recorded as skipped_busy), so a slow model can never queue up or block the fast path.
  * STALENESS: a slow result is delivered only if it is younger than MAX_AGE_S when it is read; otherwise it is rejected
    (recorded as stale_rejected).
  * LATENCY: data_to_prediction_s (tick receipt -> slow result ready) and prediction_to_delivery_s (ready -> emitted).
"""
from __future__ import annotations

import collections
import concurrent.futures as cf
import json
import time
from pathlib import Path

MAX_AGE_S = 5.0          # a slow prediction older than this when read is rejected as stale
WINDOW_S = 5.0           # short window for fast move features


class FastFeatures:
    """O(1) per tick. Keeps about WINDOW_S seconds of history per market."""

    def __init__(self):
        self.hist = collections.defaultdict(collections.deque)

    def update(self, ticker: str, t: float, yes_bid: float, yes_ask: float) -> dict:
        h = self.hist[ticker]
        h.append((t, yes_bid, yes_ask))
        while h and t - h[0][0] > WINDOW_S:
            h.popleft()
        old_t, old_bid, old_ask = h[0]
        return {
            "t": t,
            "yes_ask": yes_ask,
            "no_ask": round(1.0 - yes_bid, 4),           # executable NO ask (DOWN side)
            "up_move_5s": round(yes_ask - old_ask, 4),   # YES ask change: UP pressure
            "down_move_5s": round((1.0 - yes_bid) - (1.0 - old_bid), 4),  # NO ask change: DOWN pressure
            "span_s": round(t - old_t, 3),
        }


class SlowWorker:
    """One resident forecaster with its own single-thread executor."""

    def __init__(self, name, fn):
        self.name, self.fn = name, fn
        self.pool = cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"slow-{name}")
        self.pending = None      # (future, t_data)

    def submit(self, context, t_data: float) -> str:
        if self.pending is not None and not self.pending[0].done():
            return "skipped_busy"
        self.pending = (self.pool.submit(self.fn, context), t_data)
        return "submitted"

    def collect(self, now: float):
        """Return (status, result, timing) for a finished job; None while still running."""
        if self.pending is None or not self.pending[0].done():
            return None
        fut, t_data = self.pending
        self.pending = None
        t_ready = time.monotonic()
        try:
            result = fut.result()
        except Exception as exc:  # noqa: BLE001 - one failing model never stops the worker
            return ("engine_error", {"error": type(exc).__name__, "message": str(exc)[:160]}, None)
        timing = {"data_to_prediction_s": round(now - t_data, 4)}
        if now - t_data > MAX_AGE_S:
            return ("stale_rejected", None, timing)
        return ("ok", result, timing)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


MIN_CONTEXT = 64           # a slow job needs at least this many 1-second mid samples; otherwise it abstains
CONTEXT_CAP = 256          # newest 1-second mid samples kept per market
FORECAST_STEPS = 3         # 1-second steps ahead for the resident forecasters
RECORD_CAP = 5000          # bounded memory: only the newest records are kept in memory; counts are exact
RESERVOIR = 100000


class Worker:
    def __init__(self, forecasters: dict, log_path: Path | None = None):
        self.fast = FastFeatures()
        self.slow = {n: SlowWorker(n, f) for n, f in forecasters.items()}
        self.log_path = log_path
        self.records = collections.deque(maxlen=RECORD_CAP)
        self.counts = collections.Counter()
        self.fast_latencies = collections.deque(maxlen=RESERVOIR)   # seconds, perf_counter
        self.data_lag = collections.deque(maxlen=RESERVOIR)         # seconds: processing time - receipt time
        self.mids = collections.defaultdict(lambda: collections.deque(maxlen=CONTEXT_CAP))  # 1-second mid grid
        self._last_grid = {}
        self.slow_latencies = collections.defaultdict(lambda: collections.deque(maxlen=RESERVOIR))  # per engine, seconds

    def _emit(self, rec: dict) -> None:
        rec["emitted_monotonic"] = time.monotonic()
        self.records.append(rec)
        self.counts[f"{rec.get('kind')}:{rec.get('status', 'ok')}"] += 1
        if self.log_path is not None:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, sort_keys=True) + "\n")

    def on_tick(self, ticker: str, t: float, yes_bid: float, yes_ask: float) -> dict:
        """Fast path. Returns the fast features immediately; slow work is only submitted, never awaited."""
        start = time.perf_counter()
        feats = self.fast.update(ticker, t, yes_bid, yes_ask)
        elapsed = time.perf_counter() - start
        self.fast_latencies.append(elapsed)
        self.data_lag.append(time.time() - t)
        feats["fast_latency_s"] = round(elapsed, 9)
        self._emit({"kind": "fast", "ticker": ticker, **feats})
        mid = round((yes_bid + yes_ask) / 2.0, 4)
        if self._last_grid.get(ticker) != int(t):          # one sample per whole second (causal grid)
            self._last_grid[ticker] = int(t)
            self.mids[ticker].append(mid)
        values = list(self.mids[ticker])
        context = {"ticker": ticker, "t": t, "yes_bid": yes_bid, "yes_ask": yes_ask,
                   "values": values, "steps": FORECAST_STEPS}
        for name, worker in self.slow.items():
            if len(values) < MIN_CONTEXT:
                self._emit({"kind": "slow", "engine": name, "status": "insufficient_context",
                            "t": t, "ticker": ticker, "have": len(values)})
                continue
            status = worker.submit(context, t)
            if status == "skipped_busy":
                self._emit({"kind": "slow", "engine": name, "status": "skipped_busy", "t": t, "ticker": ticker})
        self.poll()
        return feats

    def poll(self, now: float | None = None) -> None:
        """Deliver finished slow results. Called on every tick and by the loop between ticks."""
        now = time.time() if now is None else now
        for name, worker in self.slow.items():
            done = worker.collect(now)
            if done is None:
                continue
            status, result, timing = done
            rec = {"kind": "slow", "engine": name, "status": status, "delivered_at": now}
            if result is not None:
                rec["result"] = result
            if timing:
                rec.update(timing)
                self.slow_latencies[name].append(timing["data_to_prediction_s"])
            self._emit(rec)

    def close(self):
        for w in self.slow.values():
            w.close()
