"""Engine E: empirical executable SELL-target model for 2-5 minute scalps (research -> frozen table for live shadow).

For every decision time (10 s grid) and contract side with a fresh two-sided quote and >= 315 s left:
  * entry = the executable ask observed 5 s later (manual reaction delay), only if <= the decision ask, size >= 1;
  * path  = executable bids (size >= 1, fresh rows) from entry to entry + 300 s (before the close);
  * gain  = (highest such bid reached) - entry, in cents.
Buckets: entry ask (5c bands) x time left (315-450 s, 450-600 s, > 600 s). For each bucket the TARGET offset is the
largest whole-cent gain reached in at least HIT_P of training cases; a bucket gets a target only if selling at it
nets >= MIN_NET after both Kalshi fees and it has >= MIN_N training cases. Otherwise: no target -> no BUY.

Validation (held-out, before protected windows): for entries in buckets with a target: hit rate of the target within
the window, and simulated net after fees (hit -> sell at target; not hit -> sell at the executable bid at the end of
the window; no bid -> first later bid, else settlement value). Writes the frozen table (sha256 of LF bytes).
"""
import argparse
import bisect
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_xex as rx  # noqa: E402
from research_scalp3_tpx import markets  # noqa: E402

STEP, DELAY, WIN, MIN_LEFT = 10.0, 5.0, 300.0, 315.0
HIT_P, MIN_N, MIN_NET = 0.70, 40, 0.01   # 0.70 chosen on train-only selection (see report)
LEFT_BANDS = ((315, 450), (450, 600), (600, 900))


def bucket(ask, left):
    lb = next((i for i, (a, b) in enumerate(LEFT_BANDS) if a <= left < b), None)
    if lb is None or ask is None or not 0 < ask < 1:
        return None
    return f"{int(ask * 20) * 5:02d}|{lb}"


def samples(paths, lo, hi):
    out = []
    for m in markets(paths, lo, hi):
        rows = m["rows"]
        if len(rows) < 100:
            continue
        times = [r["t"] for r in rows]
        fm = m["fee_multiplier"] or 1.0
        d = 30.0
        while d <= 900 - MIN_LEFT:
            i = sc.last_at_or_before(times, d)
            if i >= 0 and sc.fresh(rows[i]):
                for side in ("UP", "DOWN"):
                    ak, asz, bk, bsz = sc.SIDES[side]
                    a0 = rows[i][ak]
                    if a0 is None or rows[i][asz] is None or rows[i][asz] < 1 or not 0 < a0 < 1:
                        continue
                    k = sc.first_fresh_from(rows, times, d + DELAY, d + DELAY + 5,
                                            lambda r: r[ak] is not None and r[asz] is not None)
                    if k is None or rows[k][ak] > a0 + 1e-9 or rows[k][asz] < 1:
                        continue
                    paid, t0 = rows[k][ak], rows[k]["t"]
                    end = min(t0 + WIN, 899.0)
                    path = []
                    for j in range(k + 1, bisect.bisect_right(times, end)):
                        r = rows[j]
                        if sc.fresh(r) and r[bk] is not None and r[bsz] is not None and r[bsz] >= 1:
                            path.append((r["t"], r[bk]))
                    last_bid = path[-1][1] if path and path[-1][0] >= end - 10 else None
                    late = None if last_bid is not None else rx.late_exit(rows, times, end, side, paid, fm, m.get("outcome"))
                    out.append({"ticker": m["ticker"], "opens": m["opens_at"], "side": side, "d": d, "paid": paid,
                                "fm": fm, "bucket": bucket(paid, 900 - t0),
                                "max_gain_c": round((max(b for _, b in path) - paid) * 100, 4) if path else None,
                                "path": path, "end_bid": last_bid, "late_net": late})
            d += STEP
    return out


def fit(train):
    by = {}
    for s in train:
        if s["bucket"] is None or s["max_gain_c"] is None:
            continue
        by.setdefault(s["bucket"], []).append(s)
    table = {}
    for b, ss in sorted(by.items()):
        if len(ss) < MIN_N:
            continue
        gains = sorted(s["max_gain_c"] for s in ss)
        best = None
        for off in range(1, 60):
            if sum(g >= off - 1e-9 for g in gains) / len(gains) >= HIT_P:
                best = off
        if best is None:
            continue
        mid_ask = (int(b.split("|")[0]) + 2.5) / 100
        net = sc.exit_net(min(0.99, mid_ask + best / 100), mid_ask, 1.0)
        if net >= MIN_NET:
            table[b] = {"offset_c": best, "n": len(ss),
                        "train_hit_rate": round(sum(g >= best - 1e-9 for g in gains) / len(gains), 3)}
    # keep only buckets whose IN-SAMPLE net under the exit rule is positive (selection on training data only)
    keep = {}
    for b, v in table.items():
        r = evaluate({b: v}, [s for s in train if s["bucket"] == b])
        if r["net_per_signal"] is not None and r["net_per_signal"] > 0:
            keep[b] = dict(v, train_net_per_signal=r["net_per_signal"])
    return keep


def target_for(table, paid, left):
    b = bucket(paid, left)
    t = table.get(b) if b else None
    if not t:
        return None
    tgt = round(paid + t["offset_c"] / 100, 2)
    return tgt if tgt < 0.99 and sc.exit_net(tgt, paid, 1.0) >= MIN_NET else None


def evaluate(table, test):
    pm, hits, n = {}, 0, 0
    for s in test:
        tgt = target_for(table, s["paid"], 900 - s["d"] - DELAY)
        if tgt is None:
            continue
        n += 1
        hit = any(b >= tgt - 1e-9 for _, b in s["path"])
        if hit:
            net = sc.exit_net(tgt, s["paid"], s["fm"])
            hits += 1
        elif s["end_bid"] is not None:
            net = sc.exit_net(s["end_bid"], s["paid"], s["fm"])
        elif s["late_net"] is not None:
            net = s["late_net"]
        else:
            net = -s["paid"] - sc.fee(s["paid"], 1, s["fm"])
        x = pm.setdefault(s["ticker"], [0.0, 0])
        x[0] += net
        x[1] += 1
    return {"signals_with_target": n, "target_hit_rate": round(hits / n, 3) if n else None,
            "net_per_signal": round(sum(v[0] for v in pm.values()) / n, 4) if n else None,
            "net_ci95_markets": rx.cluster_ci(pm), "markets": len(pm)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--train-end", default="2026-12-02T00:00:00+00:00")
    ap.add_argument("--test-end", default="2026-12-02T03:30:00+00:00")   # XEX-TOX protected window starts here
    ap.add_argument("--out", required=True)
    ap.add_argument("--table-out", required=True)
    a = ap.parse_args()
    train = samples(a.kalshi, "2026-12-01T00:00:00+00:00", a.train_end)
    test = samples(a.kalshi, a.train_end, a.test_end)
    table = fit(train)
    rep = {"study": "Engine E empirical SELL-target table (research)", "hit_p": HIT_P, "min_net": MIN_NET,
           "train_samples": len(train), "test_samples": len(test), "buckets_with_target": len(table),
           "test": evaluate(table, test), "train_in_sample": evaluate(table, train)}
    frozen = {"version": "target-table-v1", "selection": "buckets with positive in-sample net under the exit rule", "hit_p": HIT_P, "min_net": MIN_NET, "delay_s": DELAY, "window_s": WIN,
              "left_bands": LEFT_BANDS, "trained_on": ["2026-12-01T00:00:00+00:00", a.train_end], "table": table}
    raw = json.dumps(frozen, indent=1, sort_keys=True).encode()
    Path(a.table_out).write_bytes(raw)
    rep["table_sha256_lf"] = hashlib.sha256(raw).hexdigest()
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
