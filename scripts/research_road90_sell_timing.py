"""SELL timing study on the development bundle (YES side only, exploratory, not independent).

For each entry at 36–45¢ on the holdout markets, three exit rules are compared on the same candidates:
  fixed_time        : sell at the last observed YES bid at or before entry_time + horizon.
  target_then_fixed : sell at the target price the first time the observed bid reaches entry + 25¢ within the
                      horizon; otherwise sell at the fixed-time bid.
  deterioration     : sell at the first observed bid that falls 5¢ below the running best bid since entry;
                      otherwise sell at the fixed-time bid.
Net = exit - entry - fee(entry) - fee(exit), in cents, one contract. Fees use the repository formula and are
unverified against the official schedule. Entries with no observed exit before the horizon are excluded and
counted.
"""
from __future__ import annotations

import bisect
import gzip
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_ledger as L  # noqa: E402

BUNDLE = Path(__file__).resolve().parents[2] / "handoff" / "dev_bundle_20261205" / "kalshi.jsonl.gz"
HORIZON = 180
TARGET_C = 25
DETERIORATION_C = 5
BAND = (0.36, 0.45)


def _epoch(iso):
    return datetime.fromisoformat(iso).timestamp()


def market_series(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            m = json.loads(line)
            ix = {c: i for i, c in enumerate(m["cols"])}
            opened = _epoch(m["opens_at"])
            pts = []
            for r in m["rows"]:
                bid, ask = float(r[ix["ub"]]), float(r[ix["ua"]])
                if 0 < bid < 1 and 0 < ask < 1 and ask >= bid:
                    pts.append((opened + float(r[ix["t"]]), bid, ask))
            yield m["ticker"], pts


def simulate(points, t_entry, entry_ask):
    times = [p[0] for p in points]
    i = bisect.bisect_right(times, t_entry) - 1
    if i < 0 or times[-1] < t_entry + HORIZON:
        return None
    end = bisect.bisect_right(times, t_entry + HORIZON) - 1
    fixed_bid = points[end][1]
    target = round(entry_ask + TARGET_C / 100, 4)
    path = points[i + 1:end + 1]
    tgt_bid = next((p[1] for p in path if p[1] >= target - 1e-9), None)
    best = entry_ask
    det_bid = None
    for p in path:
        best = max(best, p[1])
        if p[1] <= best - DETERIORATION_C / 100 + 1e-9:
            det_bid = p[1]
            break
    results = {"fixed_time": fixed_bid,
               "target_then_fixed": tgt_bid if tgt_bid is not None else fixed_bid,
               "deterioration": det_bid if det_bid is not None else fixed_bid}
    out = {}
    for k, exit_bid in results.items():
        out[k] = round(exit_bid * 100) - round(entry_ask * 100) - L.fee_cents(entry_ask) - L.fee_cents(exit_bid)
    return out


def run() -> dict:
    markets = list(market_series(BUNDLE))
    markets.sort(key=lambda m: m[1][0][0] if m[1] else 0)
    cut = int(len(markets) * 0.7)
    test = markets[cut:]
    nets = {k: [] for k in ("fixed_time", "target_then_fixed", "deterioration")}
    skipped = Counter()
    for ticker, pts in test:
        if not pts:
            skipped["no_points"] += 1
            continue
        times = [p[0] for p in pts]
        for j, p in enumerate(pts):
            t, bid, ask = p
            if not (BAND[0] <= ask <= BAND[1]):
                continue
            # one decision per 15 s of observation
            if j and t - pts[j - 1][0] < 15:
                continue
            res = simulate(pts, t, ask)
            if res is None:
                skipped["no_exit_before_horizon"] += 1
                continue
            for k, v in res.items():
                nets[k].append(v)
    summary = {}
    for k, vals in nets.items():
        n = len(vals)
        summary[k] = {"n": n,
                      "mean_net_cents": round(sum(vals) / n, 2) if n else None,
                      "win_fraction": round(sum(1 for v in vals if v > 0) / n, 3) if n else None}
    return {"status": "development_only", "horizon_s": HORIZON, "target_c": TARGET_C,
            "deterioration_c": DETERIORATION_C, "holdout_markets": len(test), "rules": summary,
            "skipped": dict(skipped)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
