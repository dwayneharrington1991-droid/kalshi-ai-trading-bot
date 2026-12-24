"""Price-increment and liquidity audit from recorded books (DEVELOPMENT ONLY, read-only).

1. Tick evidence: every price level that appears in the recorded books (snapshot or delta), grouped by price band.
   The observed tick in a band is the smallest gap between consecutive distinct observed prices in that band.
2. Executable depth: for each valid book state, the size available to buy YES at the best ask (NO bid at 1 - p)
   and within one cent of it. Median per band.
3. Threshold support: a move of `pct` percent of the reference price is supported only if (a) it is at least the
   observed tick in that band and (b) median executable depth at that reference price is at least MIN_DEPTH.
   Otherwise the threshold is reported as NOT SUPPORTED with the reason. No threshold is invented.
"""
from __future__ import annotations

import bisect
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as B  # noqa: E402

BANDS = [(0.0, 0.1), (0.1, 0.3), (0.3, 0.7), (0.7, 0.9), (0.9, 1.0001)]
THRESHOLD_PCTS = [0.1, 0.5, 1, 2, 3, 5, 10]
REFERENCE_PRICES = [0.40, 0.50, 0.65]
MIN_DEPTH = 10.0  # contracts; a stated research assumption, not an execution claim


def band_of(p: float):
    for lo, hi in BANDS:
        if lo <= p < hi:
            return (lo, hi)
    return None


def audit(paths) -> dict:
    prices = defaultdict(set)     # band -> observed prices
    depth = defaultdict(list)     # band -> executable size samples (buy YES at best ask, within 1 cent)
    states = 0
    for path in paths:
        book = B.Book("audit")
        for rec in B.iter_records(Path(path)):
            t = rec.get("type")
            msg = rec.get("msg") or {}
            recv = rec.get("received_at", 0.0)
            if t == "orderbook_snapshot":
                book.apply_snapshot(msg, recv)
                for p, _ in msg.get("yes_dollars_fp", []) + msg.get("no_dollars_fp", []):
                    b = band_of(round(float(p), 4))
                    if b:
                        prices[b].add(round(float(p), 4))
            elif t == "orderbook_delta":
                book.apply_delta(msg, recv)
                b = band_of(round(float(msg.get("price_dollars", -1)), 4))
                if b and msg.get("price_dollars") is not None:
                    prices[b].add(round(float(msg["price_dollars"]), 4))
            elif t == "gap_invalidated":
                book.invalidate()
            if not book.valid or not book.no:
                continue
            states += 1
            best_no = max(book.no)
            ask = round(1.0 - best_no, 4)
            b = band_of(ask)
            if not b:
                continue
            size = sum(s for p, s in book.no.items() if 1.0 - p <= ask + 0.01 + 1e-9)
            depth[b].append(size)
    tick = {}
    for b in BANDS:
        ps = sorted(prices.get(b, []))
        gaps = [round(y - x, 4) for x, y in zip(ps, ps[1:]) if y - x > 1e-9]
        tick[str(b)] = {"distinct_prices": len(ps), "min_observed_gap": min(gaps) if gaps else None,
                        "median_observed_gap": st.median(gaps) if gaps else None}
    med_depth = {str(b): (round(st.median(depth[b]), 2) if depth.get(b) else None) for b in BANDS}
    rows = []
    for ref in REFERENCE_PRICES:
        b = band_of(ref)
        for pct in THRESHOLD_PCTS:
            move = ref * pct / 100.0
            t = tick.get(str(b), {}).get("min_observed_gap")
            d = med_depth.get(str(b))
            reasons = []
            if t is None:
                reasons.append("no observed tick in band")
            elif move + 1e-9 < t:
                reasons.append(f"move {move:.5f} below observed tick {t}")
            if d is None or d < MIN_DEPTH:
                reasons.append(f"median depth {d} below {MIN_DEPTH}")
            rows.append({"reference": ref, "pct": pct, "move_dollars": round(move, 6),
                         "supported": not reasons, "reasons": reasons})
    return {"status": "development_only", "valid_states_used": states, "tick_by_band": tick,
            "median_executable_depth_by_band": med_depth, "min_depth_assumption": MIN_DEPTH, "thresholds": rows}


if __name__ == "__main__":
    import json
    print(json.dumps(audit(sys.argv[1:]), indent=1))
