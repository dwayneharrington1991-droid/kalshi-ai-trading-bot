"""SCALP3-TPX: exploratory take-profit replay for frozen S1_DV_EDGE signals (research only; no alerts, no orders).

This is NOT the preregistered SCALP3-PT confirmatory test (that starts with the first market after the S1_PT3 arm is
installed and needs 300 prospective markets). It answers, on permitted archived data, whether earlier executable
exits could turn S1's after-fee loss positive, and which settings deserve prospective attention.

Data permissions (enforced in code):
  * SCALP1 TEST markets (opens in [2026-11-24T09:45Z, 2026-11-30T00:00Z)) are never read: a market in that range
    raises ProtectedData.
  * DEV = SCALP1 development markets (opens < 2026-11-24T09:45Z), split chronologically: first 2/3 TRAIN (policy
    selection), last 1/3 VALIDATION.
  * FRESH = markets opening at/after 2026-11-30T04:35Z (SCALP3-PT registration; the 00:04-04:20Z observation window
    that motivated the hypothesis is excluded). FRESH is scored only for the policy set fixed in FRESH_SET before any
    FRESH market is read; every member is reported.

Mechanics (research_scalp primitives; same rules as the live paper service unless stated):
  * S1 signal: fair - ask >= 0.12 on a 5 s decision grid from 15 s to 840 s, the stronger side if both qualify,
    30 s cooldown between signals in a market. Every signal is evaluated independently with 1 contract (no
    position cap or loss budget, which would make the arms' entries diverge).
  * Execution delay L in (2, 3, 5, 10, 15) s on BOTH legs: entry = first fresh ask at/after signal + L (within 5 s)
    that is <= the signalled ask with displayed size >= 1, else MISSED (counted as $0 in net per signal).
    Exit = first fresh bid at/after trigger + L with size >= 1; none before close -> official settlement.
  * Exit triggers on every fresh executable bid (size >= 1), in order: stop (net <= -S), market end (870 s),
    time limit (H), target (net >= T). Net always includes both Kalshi taker fees.
  * A target trigger whose delayed execution nets < T is an "exit miss" (the price was gone by the time a human
    could sell).
  * Baselines: frozen S1 thesis exit (fair < ask, checked every 5 s; -20c stop; 240 s) and hold to settlement.
"""
import argparse
import gzip
import json
import math
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402

TEST_START, TEST_END = "2026-11-24T09:45:00+00:00", "2026-11-30T00:00:00+00:00"
FRESH_START = "2026-11-30T04:35:00+00:00"
EDGE_M, STEP_S, COOLDOWN_S, THESIS_EVERY_S = 0.12, 5.0, 30.0, 5.0
DELAYS = (2.0, 3.0, 5.0, 10.0, 15.0)
TARGETS, STOPS, HOLDS = (0.01, 0.02, 0.03, 0.05), (0.05, 0.10, 0.20, None), (60.0, 120.0, 240.0)
REGISTERED = ("grid", 0.03, 0.20, 120.0)
THESIS, SETTLE = ("thesis", None, 0.20, 240.0), ("settle", None, None, None)
POLICIES = [("grid", t, s, h) for t in TARGETS for s in STOPS for h in HOLDS] + [THESIS, SETTLE]
FRESH_SET_FIXED = [REGISTERED, THESIS, SETTLE] + [("grid", t, 0.20, 120.0) for t in TARGETS if t != 0.03]


class ProtectedData(Exception):
    pass


def t_of(iso):
    return datetime.fromisoformat(iso).timestamp()


def guard(opens_at):
    if t_of(TEST_START) <= t_of(opens_at) < t_of(TEST_END):
        raise ProtectedData(f"SCALP1 TEST market {opens_at} must never be read")


def markets(paths, lo=None, hi=None):
    """Markets with lo <= opens < hi. Protected TEST markets are skipped by their header before their rows are used;
    asking for a window that overlaps TEST is refused."""
    if lo is not None and hi is not None and t_of(lo) < t_of(TEST_END) and t_of(hi) > t_of(TEST_START):
        raise ProtectedData("requested window overlaps the SCALP1 TEST period")
    for p in paths:
        with gzip.open(p, "rt") as f:
            for line in f:
                head = line[:300]
                k = head.find('"opens_at":"')
                if k < 0:
                    continue
                opens = head[k + 12:head.index('"', k + 12)]
                if t_of(TEST_START) <= t_of(opens) < t_of(TEST_END):
                    continue                              # never parsed
                if (lo and t_of(opens) < t_of(lo)) or (hi and t_of(opens) >= t_of(hi)):
                    continue
                m = json.loads(line)
                guard(m["opens_at"])
                idx = {c: i for i, c in enumerate(m["cols"])}
                m["rows"] = [{c: r[i] for c, i in idx.items()} for r in m["rows"]]
                yield m


def first_fresh(rows, times, t, until, ok):
    return sc.first_fresh_from(rows, times, t, until, ok)


def signals(m, rows, times, feat):
    out, last = [], -1e9
    d = sc.FIRST_DECISION_S
    while d <= sc.LAST_DECISION_S:
        if d - last >= COOLDOWN_S:
            cands = []
            for side in sc.SIDES:
                f = feat(d, side)
                if f and f.get("edge") is not None and f["ask"] is not None and f["edge"] >= EDGE_M:
                    cands.append((f["edge"], side, f))
            if cands:
                _, side, f = max(cands, key=lambda c: c[0])
                out.append((d, side, f))
                last = d
        d += STEP_S
    return out


def simulate(rows, times, outcome, fm, d, side, ask_sig, L, policies, feat):
    """{policy: result dict} for one signal at delay L; None if the entry is MISSED."""
    ask_k, size_k, bid_k, bsz_k = sc.SIDES[side]
    k = first_fresh(rows, times, d + L, d + L + sc.FILL_WINDOW_S,
                    lambda r: r[ask_k] is not None and r[size_k] is not None)
    if k is None or rows[k][ask_k] > ask_sig + 1e-9 or rows[k][size_k] < 1 or not 0 < rows[k][ask_k] < 1:
        return None
    a, tf = rows[k][ask_k], times[k]
    settle = sc.settle_net(outcome, side, a, fm)
    path = [(times[j], sc.exit_net(rows[j][bid_k], a, fm)) for j in range(k + 1, len(rows))
            if times[j] < 899 and sc.fresh(rows[j]) and rows[j][bid_k] is not None and (rows[j][bsz_k] or 0) >= 1]

    def execute(tt):
        j = first_fresh(rows, times, tt + L, 899.0,
                        lambda r: r[bid_k] is not None and r[bsz_k] is not None and r[bsz_k] >= 1)
        if j is None:
            return settle, "settled (no executable bid)"
        return sc.exit_net(rows[j][bid_k], a, fm), None

    res = {}
    for pol in policies:
        kind, T, S, H = pol
        if kind == "settle":
            res[pol] = {"net": settle, "entry": a, "reason": "settle", "exit_miss": None}
            continue
        trig, why, next_thesis = None, None, tf
        for tt, net in path:
            if S is not None and net <= -S + 1e-9:
                trig, why = tt, "stop"
            elif tt >= sc.LAST_EXIT_S:
                trig, why = tt, "end"
            elif tt - tf >= H:
                trig, why = tt, "time"
            elif kind == "grid" and net >= T - 1e-9:
                trig, why = tt, "target"
            elif kind == "thesis" and tt >= next_thesis:
                next_thesis = tt + THESIS_EVERY_S
                f = feat(round(tt), side)
                if f and f.get("edge") is not None and f["edge"] < 0:
                    trig, why = tt, "thesis"
            if trig is not None:
                break
        if trig is None:
            res[pol] = {"net": settle, "entry": a, "reason": "settle (no trigger)", "exit_miss": None}
            continue
        net, note = execute(trig)
        res[pol] = {"net": net, "entry": a, "reason": note or why,
                    "exit_miss": (net is None or net < T - 1e-9) if why == "target" else None}
    return res


def run(paths, lo, hi, policies, delays):
    """Per signal records: {ticker, opens, d, side, ask, sigma, mid_move60, results{L: {pol: res}|None}}."""
    recs = []
    for m in markets(paths, lo, hi):
        rows = m["rows"]
        if len(rows) < 100 or m["outcome"] not in (0, 1):
            continue
        times = [r["t"] for r in rows]
        fm = m["fee_multiplier"] if m["fee_multiplier"] is not None else 1.0
        cache = {}

        def feat(d, side, _c=cache, _m=m, _r=rows, _t=times):
            key = (d, side)
            if key not in _c:
                bs = _c.get(("bs", d))
                if bs is None:
                    bs = _c[("bs", d)] = sc.basis_and_sigma(_r, _t, d)
                _c[key] = sc.decision_features(_m, _r, _t, d, side, basis_sigma=bs)
            return _c[key]

        for d, side, f in signals(m, rows, times, feat):
            i, j = sc.last_at_or_before(times, d), sc.last_at_or_before(times, d + 60)
            m0, m1 = sc.mid(rows[i], side), sc.mid(rows[j], side) if j >= 0 else None
            recs.append({"ticker": m["ticker"], "opens": m["opens_at"], "d": d, "side": side, "ask": f["ask"],
                         "sigma": f.get("sigma"), "mid_move60": None if m0 is None or m1 is None else m1 - m0,
                         "results": {L: simulate(rows, times, m["outcome"], fm, d, side, f["ask"], L, policies, feat)
                                     for L in delays}})
    return recs


def _boot(per_market, B=2000, seed=7):
    """95% market-clustered bootstrap CI of sum(net)/sum(n)."""
    import random
    rnd = random.Random(seed)
    keys = list(per_market)
    if len(keys) < 2:
        return None
    vals = []
    for _ in range(B):
        s = n = 0.0
        for _k in range(len(keys)):
            a, b = per_market[keys[rnd.randrange(len(keys))]]
            s += a
            n += b
        vals.append(s / n if n else 0.0)
    vals.sort()
    return [round(vals[int(0.025 * B)], 4), round(vals[int(0.975 * B) - 1], 4)]


def summarize(recs, pol, L, ci=False, sigma_cuts=None):
    sig = [r for r in recs if L in r["results"]]
    filled = [(r, r["results"][L][pol]) for r in sig if r["results"][L] is not None]
    nets = [x["net"] for _, x in filled if x["net"] is not None]
    n_sig, n_fill = len(sig), len(filled)
    per_signal = sum(nets) / n_sig if n_sig else None
    out = {"policy": list(pol), "delay_s": L, "signals": n_sig, "markets": len({r["ticker"] for r in sig}),
           "filled": n_fill, "missed_entry_rate": round(1 - n_fill / n_sig, 4) if n_sig else None,
           "net_per_signal": round(per_signal, 4) if per_signal is not None else None,
           "net_per_trade": round(sum(nets) / len(nets), 4) if nets else None,
           "total_net": round(sum(nets), 2), "win_rate": round(sum(v > 0 for v in nets) / len(nets), 3) if nets else None}
    tg = [x for _, x in filled if x["exit_miss"] is not None]
    out["target_triggers"] = len(tg)
    out["exit_miss_rate"] = round(sum(x["exit_miss"] for x in tg) / len(tg), 3) if tg else None
    out["settled_no_bid"] = sum(1 for _, x in filled if x["reason"] == "settled (no executable bid)")
    cum = peak = dd = 0.0
    for r, x in sorted(filled, key=lambda z: (z[0]["opens"], z[0]["d"])):
        cum += x["net"] or 0.0
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    out["max_drawdown"] = round(dd, 2)
    if ci:
        pm = {}
        for r in sig:
            x = r["results"][L]
            a, b = pm.get(r["ticker"], (0.0, 0))
            pm[r["ticker"]] = (a + ((x[pol]["net"] or 0.0) if x is not None else 0.0), b + 1)
        out["net_per_signal_ci95_markets"] = _boot(pm)
        groups = {}
        for r in sig:
            x = r["results"][L]
            net = (x[pol]["net"] or 0.0) if x is not None else 0.0
            labs = {"minute": "0-5m" if r["d"] < 300 else "5-10m" if r["d"] < 600 else "10-15m", "side": r["side"],
                    "entry_band": "<30c" if r["ask"] < .30 else "30-70c" if r["ask"] <= .70 else ">70c"}
            if sigma_cuts and r["sigma"] is not None:
                labs["volatility"] = ("low" if r["sigma"] < sigma_cuts[0] else
                                      "mid" if r["sigma"] < sigma_cuts[1] else "high")
            for g, lab in labs.items():
                a = groups.setdefault(g, {}).setdefault(lab, [0, 0.0])
                a[0] += 1
                a[1] += net
        out["regimes_net_per_signal"] = {g: {lab: {"signals": n, "net_per_signal": round(s / n, 4)}
                                             for lab, (n, s) in v.items()} for g, v in groups.items()}
    return out


def adverse_selection(recs, L):
    fill = [r["mid_move60"] for r in recs if r["results"].get(L) is not None and r["mid_move60"] is not None]
    miss = [r["mid_move60"] for r in recs if L in r["results"] and r["results"][L] is None
            and r["mid_move60"] is not None]
    mean = lambda v: round(sum(v) / len(v), 4) if v else None
    return {"delay_s": L, "filled_mean_mid_move_60s": mean(fill), "missed_mean_mid_move_60s": mean(miss),
            "n_filled": len(fill), "n_missed": len(miss),
            "note": "missed > filled means fills are adversely selected (the signals you get are the worse ones)"}


def key(p):
    return json.dumps(list(p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=("dev", "fresh"))
    ap.add_argument("--paths", nargs="+", required=True)
    ap.add_argument("--dev-report", help="dev report (fresh phase: selected policies are read from it)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.phase == "dev":
        recs = run(a.paths, None, TEST_START, POLICIES, DELAYS)
        opens = sorted({r["opens"] for r in recs})
        cut = opens[int(len(opens) * 2 / 3)]
        train = [r for r in recs if r["opens"] < cut]
        val = [r for r in recs if r["opens"] >= cut]
        sig = sorted(r["sigma"] for r in train if r["sigma"] is not None)
        cuts = [sig[len(sig) // 3], sig[2 * len(sig) // 3]] if sig else None
        selected = {}
        grid_train = {}
        for L in DELAYS:
            rows = [summarize(train, p, L) for p in POLICIES]
            grid_train[str(L)] = rows
            best = max((r for r in rows if r["net_per_signal"] is not None), key=lambda r: r["net_per_signal"])
            selected[str(L)] = best["policy"]
        fresh_set = FRESH_SET_FIXED + [tuple(p) for p in selected.values() if tuple(p) not in FRESH_SET_FIXED]
        report = {
            "study": "SCALP3-TPX exploratory take-profit replay (development; not the SCALP3-PT confirmatory test)",
            "train_markets": len({r["ticker"] for r in train}), "validation_markets": len({r["ticker"] for r in val}),
            "train_signals": len(train), "validation_signals": len(val), "split_open": cut,
            "sigma_tercile_cuts_train": cuts,
            "selected_on_train_by_delay": selected,
            "validation": {key(p): {str(L): summarize(val, p, L, ci=True, sigma_cuts=cuts) for L in DELAYS}
                           for p in fresh_set},
            "adverse_selection_validation": [adverse_selection(val, L) for L in DELAYS],
            "train_grid": grid_train,
            "fresh_set_fixed_before_fresh_data": [list(p) for p in fresh_set],
        }
    else:
        dev = json.load(open(a.dev_report))
        fresh_set = [tuple(p) for p in dev["fresh_set_fixed_before_fresh_data"]]
        recs = run(a.paths, FRESH_START, None, fresh_set, DELAYS)
        cuts = dev["sigma_tercile_cuts_train"]
        report = {"study": "SCALP3-TPX fresh exploratory check (not the SCALP3-PT confirmatory test)",
                  "fresh_start": FRESH_START, "markets": len({r["ticker"] for r in recs}), "signals": len(recs),
                  "first_open": min((r["opens"] for r in recs), default=None),
                  "last_open": max((r["opens"] for r in recs), default=None),
                  "results": {key(p): {str(L): summarize(recs, p, L, ci=True, sigma_cuts=cuts) for L in DELAYS}
                              for p in fresh_set},
                  "adverse_selection": [adverse_selection(recs, L) for L in DELAYS]}
    Path(a.out).write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if not isinstance(v, (dict, list))}))


if __name__ == "__main__":
    main()
