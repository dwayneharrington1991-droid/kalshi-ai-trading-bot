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


def _child_main(name: str, conn, scripts_dir: str) -> None:
    """Child process: loads ONE forecaster once, then serves requests over its pipe. Load failures are reported."""
    import os
    import sys
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    sys.path.insert(0, scripts_dir)
    try:
        import research_road90_price_dev_run as DR
        fn, _ = DR.load_forecaster(name)
    except BaseException as exc:  # noqa: BLE001
        conn.send(("load_error", f"{type(exc).__name__}: {str(exc)[:160]}"))
        return
    while True:
        msg = conn.recv()
        if msg is None:
            break
        values, steps = msg
        try:
            conn.send(("ok", fn(values, steps)))
        except Exception as exc:  # noqa: BLE001 - reported per request, never fatal to the child
            conn.send(("error", f"{type(exc).__name__}: {str(exc)[:160]}"))


class ProcessSlowWorker:
    """One forecaster in its OWN process (90198): model work cannot starve the fast path's GIL. The parent only
    sends a request and polls a pipe without blocking."""

    def __init__(self, name: str, scripts_dir: Path):
        import multiprocessing as mp
        self.name = name
        ctx = mp.get_context("spawn")
        self.parent, child = ctx.Pipe()
        self.proc = ctx.Process(target=_child_main, args=(name, child, str(scripts_dir)), daemon=True)
        self.proc.start()
        self.busy = None          # t_data of the in-flight request

    def submit(self, context, t_data: float) -> str:
        if self.busy is not None:
            return "skipped_busy"
        self.parent.send((context["values"], context["steps"]))
        self.busy = t_data
        return "submitted"

    def collect(self, now: float):
        if self.busy is None or not self.parent.poll(0):
            return None
        kind, payload = self.parent.recv()
        t_data, self.busy = self.busy, None
        if kind in ("error", "load_error"):
            return ("engine_error", {"error": payload}, None)
        timing = {"data_to_prediction_s": round(now - t_data, 4)}
        if now - t_data > MAX_AGE_S:
            return ("stale_rejected", None, timing)
        return ("ok", payload, timing)

    def close(self):
        try:
            self.parent.send(None)
        except OSError:
            pass
        self.proc.join(5)
        if self.proc.is_alive():
            self.proc.terminate()


class Worker:
    def __init__(self, forecasters: dict, log_path: Path | None = None, slow: dict | None = None,
                 flip_ledger: Path | None = None, v1_ledger: Path | None = None, route=None):
        self.fast = FastFeatures()
        self.v1 = None
        self.route = route              # optional gated delivery route: fn(ticker, t, cand) -> result dict (90209)
        self.route_latency = collections.deque(maxlen=RESERVOIR)
        self.v1_ledger = v1_ledger
        self._v1_last: dict = {}
        if v1_ledger is not None:
            import research_road90_flip_v1 as V1
            self.v1 = V1.FlipV1Rule()
            self._V1 = V1
        self.flip = None
        self.flip_ledger = flip_ledger
        if flip_ledger is not None:
            import research_road90_flip_research as FR
            self.flip = FR.FlipRule()
            self._FR = FR
            self._flip_last: dict = {}
        self.slow = slow if slow is not None else {n: SlowWorker(n, f) for n, f in forecasters.items()}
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

    def seed(self, ticker: str, t: float, yes_bid: float, yes_ask: float) -> None:
        """Backlog only: extend the causal 1-second mid history without emitting features, flips or predictions."""
        mid = round((yes_bid + yes_ask) / 2.0, 4)
        if self._last_grid.get(ticker) != int(t):
            self._last_grid[ticker] = int(t)
            self.mids[ticker].append(mid)

    def on_tick(self, ticker: str, t: float, yes_bid: float, yes_ask: float) -> dict:
        """Fast path. Returns the fast features immediately; slow work is only submitted, never awaited."""
        start = time.perf_counter()
        feats = self.fast.update(ticker, t, yes_bid, yes_ask)
        elapsed = time.perf_counter() - start
        self.fast_latencies.append(elapsed)
        self.data_lag.append(time.time() - t)
        feats["fast_latency_s"] = round(elapsed, 9)
        self._emit({"kind": "fast", "ticker": ticker, **feats})
        if self.flip is not None:
            cand = self.flip.update(ticker, t, yes_ask, round(1.0 - yes_bid, 4))
            key = (ticker, cand.get("away_from")) if cand is not None and not cand.get("abstain") else None
            if key is not None and t - self._flip_last.get(key, -1e18) < self._FR.COOLDOWN_S:
                self._emit({"kind": "flip", "status": "duplicate_suppressed", "ticker": ticker, "t": t})
            elif key is not None:
                self._flip_last[key] = t
                try:
                    self._FR.record_candidate(self.flip_ledger, ticker, t, cand)
                    self._emit({"kind": "flip", "status": "candidate_recorded", "ticker": ticker, "t": t,
                                "away_from": cand["away_from"], "band": cand.get("band")})
                except Exception as exc:  # noqa: BLE001 - a refused record is logged, never fatal
                    self._emit({"kind": "flip", "status": "record_refused", "ticker": ticker, "t": t,
                                "error": str(exc)[:160]})
        if self.v1 is not None:
            cand = self.v1.update(ticker, t, yes_bid, yes_ask)
            if cand is not None:
                key = (ticker, cand["side"])
                if t - self._v1_last.get(key, -1e18) < self._V1.COOLDOWN_S:
                    self._emit({"kind": "flip_v1", "status": "duplicate_suppressed", "ticker": ticker, "t": t})
                else:
                    self._v1_last[key] = t
                    try:
                        self._V1.record_v1(self.v1_ledger, ticker, t, cand)
                        self._emit({"kind": "flip_v1", "status": "candidate_recorded", "ticker": ticker, "t": t,
                                    "side": cand["side"], "entry_ask_c": cand["entry_ask_c"]})
                        if self.route is not None:
                            t_route = time.perf_counter()
                            res = self.route(ticker, t, cand)
                            self.route_latency.append(time.perf_counter() - t_route)
                            self._emit({"kind": "route", "status": res.get("status"), "reason": res.get("reason"),
                                        "ticker": ticker, "t": t})
                    except Exception as exc:  # noqa: BLE001 - refused records are logged, never fatal
                        self._emit({"kind": "flip_v1", "status": "record_refused", "ticker": ticker, "t": t,
                                    "error": str(exc)[:160]})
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
