"""Descriptive exchange-to-Kalshi repricing run (commands 90216/90218; pre-registered in docs/ROAD90_REPRICING_PREREG.md).
Reporting only. Results stored locally; nothing sent anywhere.
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_feed_driver as FD  # noqa: E402
import research_road90_repricing as RP  # noqa: E402
import research_road90_venue_leadlag as VL  # noqa: E402

HOME = Path.home()
REC = HOME / ".kalshi-research" / "recordings"
XV = HOME / "dual-ai-alerts" / "xvenue" / "xvenue.sqlite3"
CB = HOME / "dual-ai-alerts" / "crossmarket.sqlite3"
OUT = HOME / ".kalshi-research" / "repricing"
STALE = 5


class Spy:
    def __init__(self):
        self.raw: dict = {}

    def on_tick(self, tk, t, b, a):
        self.raw.setdefault(tk, {}).setdefault(int(t), (b + a) / 2.0)


def kalshi_raw(files) -> dict:
    spy, books = Spy(), {}
    for f in files:
        FD.drive_records(BK.iter_records(f), spy, books, emit_from=float("-inf"))
    return spy.raw


def venue_raw() -> dict:
    out = {}
    db = sqlite3.connect(f"file:{XV}?mode=ro", uri=True, timeout=5)
    try:
        lag = {}
        for ts, v, px, ml in db.execute("SELECT ts, venue, last_px, max_lag FROM xv_seconds"):
            out.setdefault(v, {})[int(ts)] = float(px)
            lag.setdefault(v, []).append(float(ml))
    finally:
        db.close()
    db = sqlite3.connect(f"file:{CB}?mode=ro", uri=True, timeout=5)
    try:
        cl = []
        for ts, px, ev, rc in db.execute("SELECT ts, price, event_ts, received_ts FROM cross_seconds WHERE product='BTC-USD'"):
            out.setdefault("coinbase", {})[int(ts)] = float(px)
            cl.append(float(rc) - float(ev))
        lag["coinbase"] = cl
    finally:
        db.close()
    return out, lag


def stale_grid(series: dict, t0: int, t1: int) -> list:
    return VL.grid(series, t0, t1)


def run() -> dict:
    t_start = time.time()
    files = sorted([p for p in REC.glob("ws_*") if int(p.name.split("_")[1].split(".")[0]) >= 1797112338],
                   key=lambda p: int(p.name.split("_")[1].split(".")[0]))
    kraw = kalshi_raw(files)
    vraw, vlag = venue_raw()
    v_lo = min(min(s) for s in vraw.values()); v_hi = max(max(s) for s in vraw.values())
    result = {"venues": sorted(vraw), "recording_files": [f.name for f in files],
              "venue_window_utc_s": [v_lo, v_hi], "markets": {}, "receipt_lag_median_s": {}}
    for v, lst in vlag.items():
        result["receipt_lag_median_s"][v] = round(statistics.median(lst), 3) if lst else None
    n_tests = len(RP.LAGS_S) * len(vraw)
    for tk, kser in kraw.items():
        k_lo, k_hi = min(kser), max(kser)
        lo, hi = max(k_lo, v_lo), min(k_hi, v_hi)
        if hi - lo < 60:
            continue
        kmid = stale_grid(kser, lo, hi)
        entry = {"overlap_s": hi - lo, "venues": {}}
        for v, vser in vraw.items():
            vg = stale_grid(vser, lo, hi)
            pts = sum(1 for a, b in zip(vg, kmid) if a is not None and b is not None)
            if pts < 2 * RP.LAGS_S[-1] + 30:
                entry["venues"][v] = {"verdict": "insufficient_overlap", "joint_points": pts}
                continue
            prof = RP.delay_profile([x if x is not None else 0.0 for x in vg],
                                    [x if x is not None else 0.0 for x in kmid], n_tests=n_tests)
            prof["joint_points"] = pts
            entry["venues"][v] = prof
        result["markets"][tk] = entry
    result["n_tests_bonferroni"] = n_tests
    result["runtime_s"] = round(time.time() - t_start, 1)
    return result


if __name__ == "__main__":
    r = run()
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"repricing_{int(time.time())}.json"
    p.write_text(json.dumps(r, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"written": str(p), "markets": list(r["markets"]), "venues": r["venues"],
                      "receipt_lag_median_s": r["receipt_lag_median_s"], "runtime_s": r["runtime_s"]}))
