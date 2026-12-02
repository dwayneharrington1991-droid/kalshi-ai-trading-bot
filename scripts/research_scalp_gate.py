"""Multi-engine scalp decision layer vs the target-table baseline (research; validation before protected windows).

Samples: research_target_table entries (10 s grid, both contracts, 5 s reaction delay, executable fills) joined with
the research_xex feature vector at the same decision time (30 s grid only, so the join uses d % 30 == 0).
Each entry has an outcome under the target exit rule (target from a table fitted on TRAIN without the positive-net
bucket filter, so every bucket can be gated): hit -> sell at target; else bid at window end (late bid/settlement).

Compared on the held-out slice (Dec 2 00:00-03:30Z), all with the same execution rules:
  BASELINE      frozen-style table: buckets with positive in-sample net (target-table-v1 rule)
  GATE[family]  logistic P(net > 0) on (bucket offset, ask, time left) + engine family features, fitted on TRAIN;
                take entries with P >= threshold chosen on TRAIN for the same coverage as BASELINE and for 2x/3x it
Families: MOM (k_mom30/120), CHART (CANDLES+CHART2), PRESSURE (FLOW+TOXICITY+DEPTH2), REVERSAL (REGIME+ANTICIP),
CROSS (COINBASE+KRAKEN+ALTS+LAG), ALL. Reports target-hit rate, signals, markets, net/signal + market-clustered CI.
Also compares duplicate-protection rules on the baseline: none, 60 s cooldown, 'state must change' (entry ask
differs from the last exit bid by >= 2c).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_target_table as tt  # noqa: E402
import research_xex as rx  # noqa: E402

G = rx.GROUPS
FAM = {"MOM": G["BASE"], "CHART": G["CANDLES"] + G["CHART2"], "PRESSURE": G["FLOW"] + G["TOXICITY"] + G["DEPTH2"],
       "REVERSAL": G["REGIME"] + ["j_exhaust"], "CROSS": G["COINBASE"] + G["KRAKEN"] + G["ALTS"] + G["LAG"]}
FAM["ALL"] = list(dict.fromkeys(sum(FAM.values(), [])))


def outcome(s, tgt):
    hit = any(b >= tgt - 1e-9 for _, b in s["path"])
    if hit:
        return True, sc.exit_net(tgt, s["paid"], s["fm"])
    if s["end_bid"] is not None:
        return False, sc.exit_net(s["end_bid"], s["paid"], s["fm"])
    if s["late_net"] is not None:
        return False, s["late_net"]
    return False, -s["paid"] - sc.fee(s["paid"], 1, s["fm"])


def summarize(items):
    pm, hits = {}, 0
    for s, hit, net in items:
        hits += hit
        x = pm.setdefault(s["ticker"], [0.0, 0])
        x[0] += net
        x[1] += 1
    n = len(items)
    return {"signals": n, "markets": len(pm), "target_hit_rate": round(hits / n, 3) if n else None,
            "net_per_signal": round(sum(v[0] for v in pm.values()) / n, 4) if n else None,
            "net_ci95_markets": rx.cluster_ci(pm)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    T0, T1, T2 = "2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00", "2026-12-02T03:30:00+00:00"
    train, test = tt.samples(a.kalshi, T0, T1), tt.samples(a.kalshi, T1, T2)
    feats = {}
    for s in rx.build(a.kalshi, rx.load_books(a.books), rx.load_cross(a.cross)):
        if s["opens"] < T2:
            feats[(s["ticker"], s["d"], s["side"])] = s["f"]
    # table fitted on TRAIN without the positive-net filter (all buckets gateable) + the v1 positive filter
    tt.HIT_P = 0.70
    by = {}
    for s in train:
        if s["bucket"] and s["max_gain_c"] is not None:
            by.setdefault(s["bucket"], []).append(s)
    full = {}
    for b, ss in by.items():
        if len(ss) < tt.MIN_N:
            continue
        gains = sorted(x["max_gain_c"] for x in ss)
        off = max([o for o in range(1, 60) if sum(g >= o for g in gains) / len(gains) >= tt.HIT_P], default=None)
        if off:
            mid = (int(b.split("|")[0]) + 2.5) / 100
            if sc.exit_net(min(.99, mid + off / 100), mid, 1.0) >= tt.MIN_NET:
                full[b] = {"offset_c": off}
    positive = tt.fit(train)

    def entries(samples, table):
        out = []
        for s in samples:
            tgt = tt.target_for(table, s["paid"], 900 - s["d"] - tt.DELAY)
            if tgt is None:
                continue
            hit, net = outcome(s, tgt)
            out.append((s, hit, net, tgt))
        return out

    rep = {"study": "multi-engine scalp gate vs target table (research)", "train": len(train), "test": len(test),
           "buckets_full": len(full), "buckets_positive": len(positive)}
    base = entries(test, positive)
    rep["BASELINE_table_v1_rule"] = summarize([(s, h, n) for s, h, n, _ in base])
    rep["UNGATED_all_buckets"] = summarize([(s, h, n) for s, h, n, _ in entries(test, full)])
    tr_e = [e for e in entries(train, full) if e[0]["d"] % 30 == 0 and (e[0]["ticker"], e[0]["d"], e[0]["side"]) in feats]
    te_e = [e for e in entries(test, full) if e[0]["d"] % 30 == 0 and (e[0]["ticker"], e[0]["d"], e[0]["side"]) in feats]
    rep["joined_train"], rep["joined_test"] = len(tr_e), len(te_e)
    base_cov = sum(1 for s, *_ in base if s["d"] % 30 == 0) / max(1, len(te_e))

    def X(es, cols):
        rows = []
        for s, _, _, tgt in es:
            f = dict(feats[(s["ticker"], s["d"], s["side"])], _off=(tgt - s["paid"]) * 100, _ask=s["paid"],
                     _left=900 - s["d"])
            rows.append({"f": f})
        return rx.matrix(rows, ["_off", "_ask", "_left"] + cols)

    gates = {}
    for fam, cols in [("NONE", [])] + list(FAM.items()):
        Xtr = X(tr_e, cols)
        y = np.array([1.0 if n > 0 else 0.0 for _, _, n, _ in tr_e])
        if len(set(y)) < 2:
            continue
        model = rx.fit(Xtr, y)
        p_tr, p_te = model(Xtr), model(X(te_e, cols))
        res = {}
        for mult in (1, 2, 3):
            cov = min(0.95, base_cov * mult)
            thr = float(np.quantile(p_tr, 1 - cov))
            res[f"coverage_x{mult}"] = summarize([(s, h, n) for (s, h, n, _), p in zip(te_e, p_te) if p >= thr])
        gates[fam] = res
    rep["GATES"] = gates
    rep["baseline_on_30s_grid"] = summarize([(s, h, n) for s, h, n, _ in base if s["d"] % 30 == 0])

    # duplicate protection rules on the baseline entries (10 s grid), one open per side, sequential
    def simulate(rule):
        out = []
        for tk in sorted({s["ticker"] for s, *_ in base}):
            for side in ("UP", "DOWN"):
                seq = sorted([e for e in base if e[0]["ticker"] == tk and e[0]["side"] == side], key=lambda e: e[0]["d"])
                busy_until, last_exit_t, last_exit_bid = -1, -1e9, None
                for s, hit, net, tgt in seq:
                    t = s["d"] + tt.DELAY
                    if t < busy_until:
                        continue
                    if rule == "cooldown60" and t - last_exit_t < 60:
                        continue
                    if rule == "state_change" and last_exit_bid is not None and abs(s["paid"] - last_exit_bid) < 0.02 \
                            and t - last_exit_t < 60:
                        continue
                    hit_t = next((pt for pt, b in s["path"] if b >= tgt - 1e-9), None)
                    end_t = hit_t if hit_t is not None else min(t + tt.WIN, 899)
                    busy_until, last_exit_t = end_t, end_t
                    last_exit_bid = tgt if hit_t is not None else s["end_bid"]
                    out.append((s, hit, net))
        return summarize(out)

    rep["DUPLICATE_RULES"] = {r: simulate(r) for r in ("none", "cooldown60", "state_change")}
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v for k, v in rep.items() if k != "GATES"}, indent=1))
    for fam, r in gates.items():
        print(fam, {k: (v["signals"], v["target_hit_rate"], v["net_per_signal"], v["net_ci95_markets"]) for k, v in r.items()})


if __name__ == "__main__":
    main()
