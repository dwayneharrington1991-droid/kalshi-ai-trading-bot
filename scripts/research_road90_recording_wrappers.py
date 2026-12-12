"""Recording-path experiment wrappers (R90-110). DEVELOPMENT ONLY. Each wrapper takes a recording path and returns a dict:
  {"experiment", "status": ok | insufficient | abstain | error, "records", "result", "reason"}.
Wrappers read recordings only through research_road90_book.iter_records (tolerant of truncated gzip) and never write.
No wrapper reports accuracy or profitability; counts are sample facts only. MIN_N = 100 per cell, as in sample_report.
"""
from __future__ import annotations

from pathlib import Path

import research_road90_book as B
import research_road90_recording_diagnosis as D
import research_road90_reversal_detector as RD

MIN_N = 100
WINDOW_S = 120


def _result(name, status, records, result=None, reason=None):
    return {"experiment": name, "status": status, "records": records, "result": result, "reason": reason}


def _count_records(path: Path) -> int:
    return sum(1 for _ in B.iter_records(path))


def integrity(path: Path, close_t=None) -> dict:
    """Integrity facts for one recording file (read-only)."""
    try:
        d = D.diagnose(str(path))
    except OSError as exc:
        return _result("integrity", "error", 0, reason=f"unreadable: {type(exc).__name__}")
    return _result("integrity", "ok", d["complete_records"],
                   {"class": d["class"], "bytes": d["bytes"], "last_received_at": d["last_received_at"]})


def book_top_series(path: Path, ticker: str) -> dict:
    """Valid top-of-book samples for one ticker, one per book-changing record: time, YES bid and ask and sizes."""
    rebuilt = B.Book(ticker)
    samples = []
    n = 0
    for rec in B.iter_records(path):
        rtype = rec.get("type")
        n += 1
        received = float(rec.get("received_at", 0.0))
        if rtype == "orderbook_snapshot" and rec["msg"].get("market_ticker") == ticker:
            rebuilt.apply_snapshot(rec["msg"], received)
        elif rtype == "orderbook_delta" and rec["msg"].get("market_ticker") == ticker:
            if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                rebuilt.invalidate()
            rebuilt.apply_delta(rec["msg"], received)
        elif rtype in ("gap_invalidated", "connected"):
            rebuilt.invalidate()
        else:
            continue
        t = rebuilt.top()
        if t is not None:
            samples.append({"t": received, **t})
    if not samples:
        return _result("book_top_series", "abstain", n, reason="no_valid_top_of_book")
    return _result("book_top_series", "ok", n, {"samples": len(samples), "first_t": samples[0]["t"],
                                                "last_t": samples[-1]["t"], "_series": samples})


def reversal_baseline(path: Path, ticker: str, close_t: float) -> dict:
    """Developing-reversal baseline (120 s) over decision times in the final window, one per second.
    Counts firings per side and the number of decisions. Counts only; no accuracy."""
    series = book_top_series(path, ticker)
    if series["status"] != "ok":
        return _result("reversal_baseline_120", "abstain", series["records"], reason=series["reason"])
    samples = series["result"]["_series"]
    times = [s["t"] for s in samples]
    ask_yes = [s["ask"] for s in samples]
    size_at_yes_ask = [s["ask_size"] for s in samples]
    bid_yes = [s["bid"] for s in samples]
    size_at_no_ask = [s["bid_size"] for s in samples]           # NO ask = 1 - YES bid; its size = YES bid size
    up = {"times": times, "ask": ask_yes, "depth": size_at_yes_ask}
    down = {"times": times, "ask": [round(1.0 - b, 4) for b in bid_yes], "depth": size_at_no_ask}
    decisions = [t for t in times if 0.0 < close_t - t <= WINDOW_S]
    fired = {"UP": 0, "DOWN": 0}
    for t in decisions:
        for side, sm in (("UP", up), ("DOWN", down)):
            if RD.detect(sm, t, close_t, WINDOW_S, side)["fired"]:
                fired[side] += 1
    status = "ok" if len(decisions) >= MIN_N else "insufficient"
    return _result("reversal_baseline_120", status, series["records"],
                   {"decisions": len(decisions), "fired_UP": fired["UP"], "fired_DOWN": fired["DOWN"], "min_n": MIN_N},
                   None if status == "ok" else f"insufficient decisions ({len(decisions)} < {MIN_N})")


REGISTRY = {
    "integrity": integrity,
    "book_top_series": book_top_series,
    "reversal_baseline_120": reversal_baseline,
}


def tickers_in(path: Path) -> list:
    """Market tickers named in a recording (read-only, single pass)."""
    seen = set()
    for rec in B.iter_records(path):
        m = rec.get("msg")
        if isinstance(m, dict) and isinstance(m.get("market_ticker"), str):
            seen.add(m["market_ticker"])
    return sorted(seen)


def scheduled_reversal_evaluation(path: Path, cache_path=None) -> dict:
    """Registered evaluation: reversal baseline per ticker, using the OFFICIAL close time from the local metadata cache.
    No network. A ticker without cached metadata abstains with 'metadata_missing'."""
    import research_road90_market_meta as MM
    kw = {} if cache_path is None else {"cache_path": cache_path}
    out = {}
    for t in tickers_in(path):
        close_t = MM.close_time_for(t, **kw)
        if close_t is None:
            out[t] = _result("reversal_baseline_120", "abstain", 0, reason="metadata_missing")
        else:
            out[t] = reversal_baseline(path, t, close_t)
    return {"experiment": "scheduled_reversal_baseline_120", "status": "ok" if out else "abstain",
            "per_ticker": out}
