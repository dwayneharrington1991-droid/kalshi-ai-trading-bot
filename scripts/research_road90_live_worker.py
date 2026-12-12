"""Live feed runner for the low-latency worker (R90-235/197). DEVELOPMENT ONLY. Research records only.

Follows the newest recording (rotating to a new file when the recorder starts one), feeds recorded market messages
through the book logic into the worker's fast path, and logs per-tick latency and drop counts. No orders, no alerts.
Usage: python research_road90_live_worker.py <seconds> <log.jsonl>
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_feed_driver as FD  # noqa: E402
import research_road90_lowlatency as LL  # noqa: E402

LIVE_WINDOW_S = 5.0
RECORD_DIR = Path.home() / ".kalshi-research" / "recordings"


def newest_recording() -> Path | None:
    files = list(RECORD_DIR.glob("ws_*.jsonl.gz*"))
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def run(seconds: float, log: Path, worker: LL.Worker, poll_s: float = 0.25) -> dict:
    deadline = time.monotonic() + seconds
    current, tail, books = None, None, {}
    ticks, rotations = 0, 0
    # Build the books from the previous complete file (snapshots live there), emitting nothing (backlog only).
    files = sorted(RECORD_DIR.glob("ws_*.jsonl.gz"), key=lambda p: p.stat().st_mtime)
    if files:
        FD.drive_records(BK.iter_records(files[-1]), worker, books, emit_from=float("inf"))
    # Startup diagnostics (90213): book state carried into the run, so a zero-tick start can be explained from the log.
    valid0 = sum(1 for b in books.values() if b.top() is not None)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": time.time(), "kind": "startup", "seed_file": files[-1].name if files else None,
                             "markets_in_books": len(books), "valid_tops": valid0}) + "\n")
    first_emit_logged = False
    while time.monotonic() < deadline:
        rec_path = newest_recording()
        if rec_path is not None and rec_path != current:
            if current is not None:
                rotations += 1
            # Keep the books across rotation: the recorder writes snapshots only into the earlier file, so resetting
            # here left deltas with no snapshot and produced zero ticks. Sequence gaps still invalidate books.
            current, tail = rec_path, FD.GzipTail(rec_path)
        if tail is None:
            time.sleep(poll_s)
            continue
        t0 = time.monotonic()
        batch = tail.poll()
        if not batch:
            time.sleep(poll_s)
            continue
        # Only messages received in the last LIVE_WINDOW_S are emitted; older backlog just rebuilds the books, so the
        # latency and lag reported are for live data, not replay (90198).
        n = FD.drive_records(batch, worker, books, emit_from=time.time() - LIVE_WINDOW_S)
        ticks += n
        if n and not first_emit_logged:
            first_emit_logged = True
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"utc": time.time(), "kind": "first_emit", "file": current.name,
                                     "seconds_since_start": round(time.monotonic() - (deadline - seconds), 3)}) + "\n")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"utc": time.time(), "file": current.name, "records": len(batch),
                                 "ticks": n, "batch_s": round(time.monotonic() - t0, 6)}) + "\n")
    def pct(values, q):
        vals = sorted(values)
        return round(vals[min(len(vals) - 1, int(q * len(vals)))], 9) if vals else None
    return {"ticks": ticks, "rotations": rotations, "counts": dict(worker.counts),
            "fast_latency_p50_s": pct(worker.fast_latencies, 0.5), "fast_latency_p99_s": pct(worker.fast_latencies, 0.99),
            "data_lag_p50_s": pct(worker.data_lag, 0.5), "data_lag_p99_s": pct(worker.data_lag, 0.99),
            "data_lag_last_s": round(worker.data_lag[-1], 3) if worker.data_lag else None,
            "file": current.name if current else None}


MODELS = ("tirex", "timesfm", "chronos2", "chronos_bolt")


def load_resident(names=MODELS) -> tuple:
    """Load each forecaster ONCE; keep it resident for the life of the process. A failed load is reported, not fatal."""
    import research_road90_price_dev_run as DR
    loaded, failed, load_s = {}, {}, {}
    for name in names:
        t0 = time.monotonic()
        try:
            fn, _ = DR.load_forecaster(name)
            loaded[name] = lambda ctx, f=fn: f(ctx["values"], ctx["steps"])
        except BaseException as exc:  # noqa: BLE001 - one model failing never stops the others
            failed[name] = f"{type(exc).__name__}: {str(exc)[:120]}"
        load_s[name] = round(time.monotonic() - t0, 2)
    return loaded, failed, load_s


if __name__ == "__main__":
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    log = Path(sys.argv[2]) if len(sys.argv) > 2 else Path.home() / ".kalshi-research" / "live_worker_log.jsonl"
    with_models = len(sys.argv) > 3 and sys.argv[3] == "models"
    slow = {}
    if with_models:
        scripts_dir = HERE
        slow = {n: LL.ProcessSlowWorker(n, scripts_dir) for n in MODELS}   # each model loads once in its own process
    ledger = Path.home() / ".kalshi-research" / "prospective" / "flip_v0.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    v1_ledger = Path.home() / ".kalshi-research" / "prospective" / "flip_v1.jsonl"
    import research_road90_delivery as D
    import research_road90_v1_gate as G
    pipeline = D.Pipeline(D.MockTransport(), clock=time.time)   # mock transport: no network, nothing sent live
    w = LL.Worker({}, slow=slow, flip_ledger=ledger, v1_ledger=v1_ledger,
                  route=lambda tk, t, c: G.route(pipeline, tk, t, c))
    loaded, failed, load_s = ({n: True for n in slow}, {}, {})
    summary = run(secs, log, w)
    summary["models_loaded"] = sorted(loaded)
    summary["models_failed"] = failed
    summary["model_load_s"] = load_s
    summary["slow_data_to_prediction_p50_s"] = {n: sorted(d)[len(d) // 2] for n, d in w.slow_latencies.items() if d}
    summary["slow_counts"] = {k: v for k, v in w.counts.items() if k.startswith("slow:")}
    summary["route_counts"] = {k: v for k, v in w.counts.items() if k.startswith("route:")}
    summary["route_latency_p50_s"] = (sorted(w.route_latency)[len(w.route_latency) // 2] if w.route_latency else None)
    summary["mock_transport_sent"] = len(pipeline.transport.sent)
    print(json.dumps(summary, indent=1, default=str))
    w.close()
