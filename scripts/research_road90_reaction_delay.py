"""Reaction delays: each exit is sent when its trigger fires, and fills at the last price KNOWN at trigger + delay.

Causal rule: the fill price is the last recorded bid with time <= trigger_t + delay (never a later one). Delays 0, 3, 5,
10, 15 s. Matched candidates per cell, same entries for every delay; fees from the repository formula (unverified).
Triggers: fixed_time at entry+horizon; target_then_fixed at the first bid >= entry+target; deterioration at the first
bid DETERIORATION_C below the running best. If a trigger never fires, the fixed-time trigger is used.
DEVELOPMENT ONLY. Cells here: horizon 180 s, target +25c, all bands, UP and DOWN (the primary cell family).
"""
from __future__ import annotations

import bisect
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_sell_timing as ST  # noqa: E402
import research_road90_ledger as L  # noqa: E402
import research_road90_targets as TG  # noqa: E402
import research_road90_exit_grid as G  # noqa: E402

DELAYS = [0, 3, 5, 10, 15]
HORIZON = 180
TARGET_C = 25
EXITS = ("fixed_time", "target_then_fixed", "deterioration")


def bid_known_at(points, t):
    times = [p[0] for p in points]
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else points[i][1]


def simulate_delay(points, t_entry, entry_ask, delay):
    times = [p[0] for p in points]
    i = bisect.bisect_right(times, t_entry) - 1
    horizon_t = t_entry + HORIZON
    if i < 0 or times[-1] < horizon_t + max(DELAYS):
        return None
    end = bisect.bisect_right(times, horizon_t) - 1
    path = points[i + 1:end + 1]
    target = round(entry_ask + TARGET_C / 100, 4)
    tgt_t = next((p[0] for p in path if p[1] >= target - 1e-9), None)
    best, det_t = entry_ask, None
    for p in path:
        best = max(best, p[1])
        if p[1] <= best - G.DETERIORATION_C / 100 + 1e-9:
            det_t = p[0]
            break
    triggers = {"fixed_time": horizon_t,
                "target_then_fixed": tgt_t if tgt_t is not None else horizon_t,
                "deterioration": det_t if det_t is not None else horizon_t}
    e_c = round(entry_ask * 100)
    fee_in = L.fee_cents(entry_ask)
    out = {}
    for k, trig in triggers.items():
        bid = bid_known_at(points, trig + delay)
        if bid is None:
            return None
        out[k] = round(bid * 100) - e_c - fee_in - L.fee_cents(bid)
    return out


def run():
    markets = list(ST.market_series(ST.BUNDLE))
    markets.sort(key=lambda m: m[1][0][0] if m[1] else 0)
    sides = {"UP": markets, "DOWN": [(tk, G.mirror(pts)) for tk, pts in markets]}
    cells = defaultdict(lambda: defaultdict(list))
    for side, series in sides.items():
        for tk, pts in series:
            if not pts:
                continue
            for j, (t, bid, ask) in enumerate(pts):
                if j and t - pts[j - 1][0] < 15:
                    continue
                for lo, hi, bname in TG.BANDS:
                    if not (lo <= ask <= hi):
                        continue
                    for d in DELAYS:
                        res = simulate_delay(pts, t, ask, d)
                        if res is None:
                            continue
                        for ex, v in res.items():
                            cells[(side, bname, d)][ex].append(v)
    out = []
    for key in sorted(cells):
        row = {"side": key[0], "band": key[1], "delay_s": key[2], "n": len(cells[key]["fixed_time"])}
        for ex in EXITS:
            vals = cells[key][ex]
            row[ex] = round(sum(vals) / len(vals), 2) if vals else None
        out.append(row)
    return out


if __name__ == "__main__":
    res = run()
    outp = Path.home() / ".kalshi-research" / "reaction_delay.json"
    outp.write_text(json.dumps({"status": "development_only", "horizon_s": HORIZON, "target_c": TARGET_C,
                                "delays_s": DELAYS, "rows": res}, indent=1), encoding="utf-8")
    print("rows", len(res), "wrote", outp)
