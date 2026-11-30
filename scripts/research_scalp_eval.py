"""SCALP1 evaluation (research / paper only). Rules and grids are frozen in research_artifacts/scalp1/spec.json.

  describe  model-free probabilities of profitable contract-price moves (DEVELOPMENT and TEST reported separately)
  select    choose each strategy's parameter + exit policy on DEVELOPMENT only; writes the frozen selection
  test      apply the frozen selection ONCE to TEST markets; refuses to run without a selection file

All entries/exits come from research_scalp's causal fill model (executable asks/bids, 2 s latency, displayed size,
Kalshi fees on both legs). One open position per market; 30 s re-entry cooldown; $0.60 per-market session loss cap.
"""
import argparse
import json
import math
import random
import sys
from bisect import bisect_left
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402

TARGETS = (0.03, 0.05, 0.10, 0.15)
STOPS = (0.05, 0.10, 0.20, None)
HOLDS = (30, 60, 120, 240)
GRID_POLICIES = [("grid", t, s, h) for t in TARGETS for s in STOPS for h in HOLDS]
EXTRA_POLICIES = [("trail", 0.05, None, 240), ("thesis", None, 0.20, 240), ("settle", None, None, None)]
POLICIES = GRID_POLICIES + EXTRA_POLICIES
COOLDOWN_S = 30.0            # between entry signals of one strategy in one market (amendment A)
# position cap, outstanding-cost cap and loss budget: research_scalp.entry_allowed (shared with the live service)
STRATEGIES = {
    "S0_ALL": [None],
    "S1_DV_EDGE": [0.03, 0.05, 0.08, 0.12],
    "S2_MOMENTUM_LAG": [1.0, 1.5, 2.0],
    "S3_CHEAP_REVERSAL": [0.5, 1.0, 1.5],
    "S4_ENGINE_EDGE": [0.03, 0.05, 0.08, 0.12],
}


def fires(strategy, p, f):
    """Entry rule on causal decision features f (None-valued inputs never fire)."""
    if f.get("ask") is None:
        return False
    if strategy == "S0_ALL":
        return True
    if strategy == "S1_DV_EDGE":
        return f["edge"] is not None and f["edge"] >= p
    if strategy == "S2_MOMENTUM_LAG":
        return f["ret30"] is not None and f["qmom30"] is not None and f["ret30"] >= p and f["qmom30"] <= 0.02
    if strategy == "S3_CHEAP_REVERSAL":
        return (0.10 <= f["ask"] <= 0.30 and f["ret120"] is not None and f["ret15"] is not None
                and f["ret120"] <= -1 and f["ret15"] >= p)
    if strategy == "S4_ENGINE_EDGE":
        return f["engine_edge"] is not None and f["engine_edge"] >= p
    raise ValueError(strategy)


def score(strategy, f):
    """Tie-break when both sides fire at the same decision: the stronger signal."""
    return {"S1_DV_EDGE": f.get("edge"), "S4_ENGINE_EDGE": f.get("engine_edge"),
            "S2_MOMENTUM_LAG": f.get("ret30"), "S3_CHEAP_REVERSAL": f.get("ret15")}.get(strategy) or 0.0


def thesis_broken(strategy, f):
    if strategy == "S1_DV_EDGE":
        return f["edge"] is not None and f["edge"] < 0
    if strategy in ("S2_MOMENTUM_LAG", "S3_CHEAP_REVERSAL"):
        return f["ret15"] is not None and f["ret15"] <= -1
    return False


class Market:
    def __init__(self, m):
        self.m, self.rows = m, m["rows"]
        self.times = [r["t"] for r in self.rows]
        self.fm = m["fee_multiplier"] if m["fee_multiplier"] is not None else 1.0
        self.feat, self.fill, self.paths = {}, {}, {}
        d = sc.FIRST_DECISION_S
        while d <= sc.LAST_DECISION_S:
            i = sc.last_at_or_before(self.times, d)
            for side in sc.SIDES:
                if i >= 0 and sc.fresh(self.rows[i]) and self.rows[i][sc.SIDES[side][0]] is not None:
                    self.feat[(d, side)] = sc.decision_features(m, self.rows, self.times, d, side)
                    self.fill[(d, side)] = sc.fill_entry(self.rows, self.times, d, side)
            d += sc.DECISION_STEP_S
        self._fcache = {}

    def features_at(self, t, side):
        key = (t, side)
        if key not in self._fcache:
            self._fcache[key] = sc.decision_features(self.m, self.rows, self.times, t, side)
        return self._fcache[key]

    def path(self, d, side):
        if (d, side) not in self.paths:
            k, a = self.fill[(d, side)]
            self.paths[(d, side)] = sc.net_path(self.rows, self.times, k, a, side, self.fm, horizon=900)
        return self.paths[(d, side)]

    def exit(self, d, side, policy, strategy):
        """(net, exit_time, hold_s, reason) for the position filled at decision d under the exit policy."""
        k, a = self.fill[(d, side)]
        tf = self.times[k]
        if policy[0] == "settle":
            net = sc.settle_net(self.m["outcome"], side, a, self.fm)
            return None if net is None else (net, 900.0, 900.0 - tf, "SETTLE")
        kind, target, stop, hold = policy
        deadline = min(tf + hold, sc.LAST_EXIT_S)
        decide, reason, best, next_thesis = None, None, -math.inf, tf + 5
        for t, net in self.path(d, side):
            if t + tf > deadline:
                break
            best = max(best, net)
            if kind == "grid" and net >= target - 1e-9:
                decide, reason = t + tf, "TARGET"
            elif stop is not None and net <= -stop + 1e-9:
                decide, reason = t + tf, "STOP"
            elif kind == "trail" and best >= target - 1e-9 and net <= best / 2:
                decide, reason = t + tf, "TRAIL"
            elif kind == "thesis" and t + tf >= next_thesis:
                next_thesis = t + tf + 5
                if thesis_broken(strategy, self.features_at(t + tf, side)):
                    decide, reason = t + tf, "THESIS"
            if decide is not None:
                break
        if decide is None:
            decide, reason = deadline, "TIME"
        sold = sc.sell_at(self.rows, self.times, decide, side, a, self.fm)
        if sold is None:                                   # no executable bid before the close: it settles
            net = sc.settle_net(self.m["outcome"], side, a, self.fm)
            return None if net is None else (net, 900.0, 900.0 - tf, reason + "_NO_BID_SETTLED")
        return sold[1], sold[0], sold[0] - tf, reason


def replay(mk, strategy, p, policy):
    """Sequential non-overlapping trades in one market. Returns per-trade dicts and counters."""
    trades, signals, missed, last_entry = [], 0, 0, -1e9
    exits = []                    # (exit time, net) of entered positions
    d = sc.FIRST_DECISION_S
    while d <= sc.LAST_DECISION_S:
        open_pos = [(e, 1) for te, _, e in exits if te > d]
        session = sum(n for te, n, _ in exits if te <= d)       # realised P&L
        if d - last_entry >= COOLDOWN_S and len(open_pos) < sc.MAX_OPEN:
            cands = [((1.0 if (s == "UP") == (int(d // 60) % 2 == 0) else 0.0) if strategy == "S0_ALL"
                      else score(strategy, mk.feat[(d, s)]), s) for s in sc.SIDES
                     if (d, s) in mk.feat and fires(strategy, p, mk.feat[(d, s)])]
            if cands:
                side = max(cands)[1]
                ok, _why = sc.entry_allowed(open_pos, session, mk.feat[(d, side)]["ask"], 1,
                                            None if policy[0] == "settle" else policy[2], mk.fm)
                if not ok:
                    d += sc.DECISION_STEP_S
                    continue
                signals += 1
                last_entry = d                                   # cooldown starts at the signal (as live)
                if mk.fill[(d, side)] is None:
                    missed += 1
                else:
                    res = mk.exit(d, side, policy, strategy)
                    if res is not None:
                        net, t_exit, hold, reason = res
                        k, a = mk.fill[(d, side)]
                        trades.append({"d": d, "side": side, "entry": a, "net": net, "hold": hold, "reason": reason,
                                       "exit_time": t_exit,
                                       "fill_delay": mk.times[k] - d, "ask_bucket": bucket(a),
                                       "mae_before_exit": min([v for t, v in mk.path(d, side)
                                                               if t <= hold] or [0.0])})
                        exits.append((t_exit, net, a))
        d += sc.DECISION_STEP_S
    return trades, signals, missed


def bucket(a):
    for lo, hi in ((0, .10), (.10, .30), (.30, .50), (.50, .70), (.70, .90), (.90, 1.01)):
        if lo <= a < hi:
            return f"{lo:.2f}-{min(hi, 1):.2f}"


def split_markets(paths_file, dev_fraction=0.6):
    heads = []
    for m in sc.load(paths_file):
        heads.append((m["opens_at"], m["ticker"]))
    heads.sort()
    cut = int(len(heads) * dev_fraction)
    return {t for _, t in heads[:cut]}, {t for _, t in heads[cut:]}, (heads[cut][0] if cut < len(heads) else None)


def summarize(per_market, reps=2000, seed=7):
    """per_market: list of (ticker, opens_at, trades, signals, missed)."""
    all_trades = [t for _, _, ts_, _, _ in per_market for t in ts_]
    n = len(all_trades)
    out = {"markets": len(per_market), "signals": sum(x[3] for x in per_market),
           "missed_fills": sum(x[4] for x in per_market), "trades": n}
    if not n:
        return out
    nets = [t["net"] for t in all_trades]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    cum, peak, dd = 0.0, 0.0, 0.0
    for _, _, ts_, _, _ in sorted(per_market, key=lambda x: x[1]):
        for t in ts_:
            cum += t["net"]
            peak = max(peak, cum)
            dd = min(dd, cum - peak)
    dips = [t for t in all_trades if t["mae_before_exit"] < -0.03]
    days = {}
    for _, opens, ts_, _, _ in per_market:
        days[opens[:10]] = days.get(opens[:10], 0.0) + sum(t["net"] for t in ts_)
    traded_markets = [sum(t["net"] for t in ts_) for _, _, ts_, _, _ in per_market if ts_]
    out.update({
        "net_total": sum(nets), "net_per_trade": sum(nets) / n, "win_rate": len(wins) / n,
        "avg_win": sum(wins) / len(wins) if wins else None, "avg_loss": sum(losses) / len(losses) if losses else None,
        "max_drawdown": dd, "avg_hold_s": sum(t["hold"] for t in all_trades) / n,
        "avg_fill_delay_s": sum(t["fill_delay"] for t in all_trades) / n,
        "fill_rate": n / out["signals"] if out["signals"] else None,
        "recovered_after_dip_gt_3c": (sum(1 for t in dips if t["net"] > 0) / len(dips)) if dips else None,
        "dips_gt_3c": len(dips),
        "profitable_days": f"{sum(1 for v in days.values() if v > 0)}/{len(days)}",
        "profitable_traded_markets": f"{sum(1 for v in traded_markets if v > 0)}/{len(traded_markets)}",
        "exit_reasons": {r: sum(1 for t in all_trades if t["reason"] == r) for r in {t["reason"] for t in all_trades}},
        "by_side": {s: _mini([t for t in all_trades if t["side"] == s]) for s in sc.SIDES},
        "by_ask_bucket": {b: _mini([t for t in all_trades if t["ask_bucket"] == b])
                          for b in sorted({t["ask_bucket"] for t in all_trades})},
        "by_elapsed": {lab: _mini([t for t in all_trades if lo <= t["d"] < hi])
                       for lab, lo, hi in (("0-5m", 0, 300), ("5-10m", 300, 600), ("10-15m", 600, 900))},
    })
    rng = random.Random(seed)
    sums = [(sum(t["net"] for t in ts_), len(ts_)) for _, _, ts_, _, _ in per_market]
    boot = []
    for _ in range(reps):
        s = k = 0
        for _ in range(len(sums)):
            a, b = sums[rng.randrange(len(sums))]
            s += a
            k += b
        boot.append(s / k if k else 0.0)
    boot.sort()
    out["net_per_trade_ci95"] = [boot[int(0.025 * reps)], boot[int(0.975 * reps) - 1]]
    out["p_one_sided_net_le_0"] = sum(1 for b in boot if b <= 0) / reps
    return out


def _mini(ts_):
    if not ts_:
        return {"trades": 0}
    nets = [t["net"] for t in ts_]
    return {"trades": len(ts_), "net_per_trade": sum(nets) / len(ts_), "win_rate": sum(x > 0 for x in nets) / len(ts_)}


def run(paths_file, tickers, configs):
    """configs: list of (strategy, param, policy). Returns {config index: per_market list}."""
    res = {i: [] for i in range(len(configs))}
    for m in sc.load(paths_file):
        if m["ticker"] not in tickers or len(m["rows"]) < 100:
            continue
        mk = Market(m)
        for i, (s, p, pol) in enumerate(configs):
            trades, sig, miss = replay(mk, s, p, pol)
            res[i].append((m["ticker"], m["opens_at"], trades, sig, miss))
    return res


def select(args):
    dev, test, test_first = split_markets(args.paths)
    configs = [(s, p, pol) for s, ps in STRATEGIES.items() for p in ps for pol in POLICIES]
    res = run(args.paths, dev, configs)
    best = {}
    table = []
    for i, (s, p, pol) in enumerate(configs):
        trades = [t for x in res[i] for t in x[2]]
        if not trades:
            continue
        mean = sum(t["net"] for t in trades) / len(trades)
        table.append({"strategy": s, "param": p, "policy": pol, "trades": len(trades), "net_per_trade": mean})
        mode = "settle" if pol[0] == "settle" else "scalp"
        key = (s, mode)
        if len(trades) >= 30 and (key not in best or mean > best[key]["net_per_trade"] + 1e-12):
            best[key] = {"strategy": s, "mode": mode, "param": p, "policy": pol, "dev_trades": len(trades),
                         "net_per_trade": mean, "dev_summary": summarize(res[i], reps=500)}
    out = {"development_markets": len(dev), "test_markets": len(test), "test_first_open": test_first,
           "selection": list(best.values()), "all_dev_configs": table}
    json.dump(out, open(args.out, "w"), indent=1, default=str)
    for b in best.values():
        print(b["strategy"], b["mode"], b["param"], b["policy"], b["dev_trades"], round(b["net_per_trade"], 4))


def test(args):
    sel = json.load(open(args.selection))
    dev, test_t, _ = split_markets(args.paths)
    chosen = [(b["strategy"], b["param"], tuple(b["policy"])) for b in sel["selection"]]
    # Benchmark: S0_ALL with each chosen exit policy (buying at the market's own price), paired by market.
    bench = [("S0_ALL", None, pol) for _, _, pol in chosen]
    res = run(args.paths, test_t, chosen + bench)
    out = {"test_markets": len(test_t), "results": []}
    for i, b in enumerate(sel["selection"]):
        sm = summarize(res[i])
        bm = summarize(res[len(chosen) + i])
        diffs = {}
        for (tk, _, ts_, _, _), (_, _, bs, _, _) in zip(res[i], res[len(chosen) + i]):
            diffs[tk] = (sum(t["net"] for t in ts_), len(ts_), sum(t["net"] for t in bs), len(bs))
        sm["benchmark_S0_same_exit"] = {k: bm.get(k) for k in ("trades", "net_per_trade", "net_per_trade_ci95",
                                                               "win_rate")}
        sm["supported"] = bool(sm.get("trades", 0) >= 50 and sm["net_per_trade_ci95"][0] > 0
                               and sm["p_one_sided_net_le_0"] < 0.05 / 12
                               and sm["net_per_trade"] > (bm.get("net_per_trade") or 0))
        out["results"].append({**{k: b[k] for k in ("strategy", "mode", "param", "policy")}, "test": sm})
    json.dump(out, open(args.out, "w"), indent=1, default=str)


def describe(args):
    """Model-free: for every observed decision quote (15 s grid) and side, the chance a 1-contract taker entry is
    filled and later reaches each NET target within each horizon, before each stop; MFE/MAE; time to target;
    recovery after an adverse move. Reported separately for DEVELOPMENT and TEST."""
    dev, test_t, _ = split_markets(args.paths)
    agg = {}
    for m in sc.load(args.paths):
        if len(m["rows"]) < 100:
            continue
        part = "development" if m["ticker"] in dev else "test"
        mk = Market(m)
        for (d, side), f in mk.feat.items():
            key = (part, side, bucket(f["ask"]) if f["ask"] is not None else "none")
            a = agg.setdefault(key, {"decisions": 0, "filled": 0, "hit": {}, "hit_before_stop": {}, "mfe": [],
                                     "mae": [], "t_hit05": [], "dip_then_recover": [0, 0], "settle": []})
            a["decisions"] += 1
            if mk.fill[(d, side)] is None:
                continue
            a["filled"] += 1
            p = mk.path(d, side)
            k, entry = mk.fill[(d, side)]
            within = [(t, v) for t, v in p if t <= 240]
            a["mfe"].append(max((v for _, v in within), default=None))
            a["mae"].append(min((v for _, v in within), default=None))
            for x in TARGETS:
                for h in (30, 60, 120, 180, 240):
                    hit = any(v >= x - 1e-9 for t, v in within if t <= h)
                    a["hit"].setdefault(f"{x}@{h}", [0, 0])
                    a["hit"][f"{x}@{h}"][0] += hit
                    a["hit"][f"{x}@{h}"][1] += 1
                for s in (0.05, 0.10, 0.20):
                    first_hit = next((t for t, v in within if v >= x - 1e-9), None)
                    first_stop = next((t for t, v in within if v <= -s + 1e-9), None)
                    ok = first_hit is not None and (first_stop is None or first_hit < first_stop)
                    a["hit_before_stop"].setdefault(f"{x}|{s}", [0, 0])
                    a["hit_before_stop"][f"{x}|{s}"][0] += ok
                    a["hit_before_stop"][f"{x}|{s}"][1] += 1
            t05 = next((t for t, v in within if v >= 0.05 - 1e-9), None)
            if t05 is not None:
                a["t_hit05"].append(t05)
            dip = next((i for i, (t, v) in enumerate(within) if v <= -0.05), None)
            if dip is not None:
                a["dip_then_recover"][1] += 1
                a["dip_then_recover"][0] += any(v >= 0 for _, v in within[dip:])
            s_net = sc.settle_net(m["outcome"], side, entry, mk.fm)
            if s_net is not None:
                a["settle"].append(s_net)
    out = {}
    for (part, side, b), a in sorted(agg.items()):
        mf = [x for x in a["mfe"] if x is not None]
        ma = [x for x in a["mae"] if x is not None]
        out.setdefault(part, {}).setdefault(side, {})[b] = {
            "decisions": a["decisions"], "filled": a["filled"],
            "p_hit_net_target_within": {k: v[0] / v[1] for k, v in a["hit"].items() if v[1]},
            "p_hit_target_before_stop_240s": {k: v[0] / v[1] for k, v in a["hit_before_stop"].items() if v[1]},
            "mfe_median": sorted(mf)[len(mf) // 2] if mf else None,
            "mae_median": sorted(ma)[len(ma) // 2] if ma else None,
            "median_s_to_plus5c": sorted(a["t_hit05"])[len(a["t_hit05"]) // 2] if a["t_hit05"] else None,
            "p_recover_to_breakeven_after_minus5c": (a["dip_then_recover"][0] / a["dip_then_recover"][1]
                                                     if a["dip_then_recover"][1] else None),
            "hold_to_settlement_net_per_contract": sum(a["settle"]) / len(a["settle"]) if a["settle"] else None,
        }
    json.dump(out, open(args.out, "w"), indent=1)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("describe", "select"):
        v = sub.add_parser(name)
        v.add_argument("--paths", required=True)
        v.add_argument("--out", required=True)
    t = sub.add_parser("test")
    t.add_argument("--paths", required=True)
    t.add_argument("--selection", required=True)
    t.add_argument("--out", required=True)
    a = ap.parse_args()
    {"describe": describe, "select": select, "test": test}[a.cmd](a)


if __name__ == "__main__":
    main()
