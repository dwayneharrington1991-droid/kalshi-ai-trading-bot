"""Exit comparison per cell: fixed-time, target-then-fixed and deterioration exits on MATCHED candidates, after fees.

Matching: for each cell (side, entry band, target, horizon) every candidate entry is scored under all three exits, so the
three means are over the same entries. Side: UP uses the YES quotes as recorded; DOWN mirrors them (entry = NO ask =
1 - YES bid; exit = NO bid = 1 - YES ask). Fees: research_road90_ledger.fee_cents on entry and exit (repository formula,
not verified against the official schedule). Rules are fixed, not fitted, so all markets are used; the holdout split is
also reported. DEVELOPMENT ONLY.
Exits: fixed_time = bid at entry+horizon; target_then_fixed = first bid >= entry+target, else fixed; deterioration = first
bid that falls DETERIORATION_C below the running best bid since entry, else fixed.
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

HORIZONS = [120, 180, 210, 240, 270, 300]
TARGETS_C = [5, 10, 15, 20, 25, 30, 35, 40]
MIN_CANDIDATES = 100    # reporting minimum for a cell to be read at all (a choice, not a validated threshold)
MIN_MARKETS = 15        # candidates in one market are highly correlated; both minima must be met
DETERIORATION_C = 5
EXITS = ("fixed_time", "target_then_fixed", "deterioration")


def mirror(points):
    return [(t, round(1 - ask, 4), round(1 - bid, 4)) for (t, bid, ask) in points]


def simulate(points, t_entry, entry_ask, horizon, target_c):
    times = [p[0] for p in points]
    i = bisect.bisect_right(times, t_entry) - 1
    if i < 0 or times[-1] < t_entry + horizon:
        return None
    end = bisect.bisect_right(times, t_entry + horizon) - 1
    path = points[i + 1:end + 1]
    fixed = points[end][1]
    target = round(entry_ask + target_c / 100, 4)
    tgt = next((p[1] for p in path if p[1] >= target - 1e-9), None)
    best, det = entry_ask, None
    for p in path:
        best = max(best, p[1])
        if p[1] <= best - DETERIORATION_C / 100 + 1e-9:
            det = p[1]
            break
    exits = {"fixed_time": fixed,
             "target_then_fixed": tgt if tgt is not None else fixed,
             "deterioration": det if det is not None else fixed}
    e_c = round(entry_ask * 100)
    fee_in = L.fee_cents(entry_ask)
    return {k: round(x * 100) - e_c - fee_in - L.fee_cents(x) for k, x in exits.items()}


def run():
    markets = list(ST.market_series(ST.BUNDLE))
    markets.sort(key=lambda m: m[1][0][0] if m[1] else 0)
    cut = int(len(markets) * 0.7)
    sides = {"UP": [(tk, pts) for tk, pts in markets], "DOWN": [(tk, mirror(pts)) for tk, pts in markets]}
    cells = defaultdict(lambda: {"all": defaultdict(list), "holdout": defaultdict(list), "markets": set()})
    for side, series in sides.items():
        for idx, (tk, pts) in enumerate(series):
            if not pts:
                continue
            part = "holdout" if idx >= cut else None
            for j, (t, bid, ask) in enumerate(pts):
                if j and t - pts[j - 1][0] < 15:
                    continue
                for lo, hi, bname in TG.BANDS:
                    if not (lo <= ask <= hi):
                        continue
                    for h in HORIZONS:
                        for tc in TARGETS_C:
                            res = simulate(pts, t, ask, h, tc)
                            if res is None:
                                continue
                            key = (side, bname, f"+{tc}c", h)
                            cells[key]["markets"].add(tk)
                            for k, v in res.items():
                                cells[key]["all"][k].append(v)
                                if part:
                                    cells[key]["holdout"][k].append(v)
    out = []
    for key in sorted(cells):
        rec = {"side": key[0], "band": key[1], "target": key[2], "horizon_s": key[3],
               "markets": len(cells[key]["markets"])}
        n_all = len(cells[key]["all"]["fixed_time"])
        rec["sufficient"] = n_all >= MIN_CANDIDATES and rec["markets"] >= MIN_MARKETS
        for part in ("all", "holdout"):
            n = len(cells[key][part]["fixed_time"])
            rec[part] = {"n": n}
            for k in EXITS:
                vals = cells[key][part][k]
                rec[part][k] = round(sum(vals) / n, 2) if n else None
        out.append(rec)
    return out


if __name__ == "__main__":
    res = run()
    outp = Path.home() / ".kalshi-research" / "exit_grid.json"
    outp.write_text(json.dumps({"status": "development_only", "cells": res}, indent=1), encoding="utf-8")
    print("cells", len(res), "wrote", outp)
