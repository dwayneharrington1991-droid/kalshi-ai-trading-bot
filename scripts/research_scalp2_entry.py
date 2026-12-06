"""SCALP2-E entry execution study (SCALP2 amendment E; development markets only; SCALP1 TEST never read).

Scenarios: latency [2, 5, 10] s x entry [ask, ask+1c, ask+2c, any price, resting at the bid]; exits +5/-10/240 s
with the same latency. Signal sets: ALL validation decisions (30 s grid) and the TOP DECILE of a 240 s target-hit
model fitted on TRAIN (threshold = TRAIN 90th percentile of predicted probability).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_scalp_eval as ev  # noqa: E402
import research_scalp2 as s2  # noqa: E402

LATENCIES = (2.0, 5.0, 10.0)
HUMAN_LATENCIES = (3.0, 5.0, 10.0, 15.0)
ENTRIES = ("ask", "ask+1c", "ask+2c", "any", "rest_bid")
EXIT = (0.05, 0.10, 240)
REST_WINDOW = 30.0
GRID = 30.0


def post_arrival_quote(row, elapsed, arrival):
    return sc.fresh(row) and elapsed - row["quote_age"] >= arrival


def fill(mk, d, side, latency, entry):
    ask_k, size_k, bid_k = sc.SIDES[side][0], sc.SIDES[side][1], sc.SIDES[side][2]
    i = sc.last_at_or_before(mk.times, d)
    if i < 0:
        return None
    dec = mk.rows[i]
    if (not sc.fresh(dec) or dec["quote_age"] + d - mk.times[i] > sc.MAX_QUOTE_AGE_S
            or dec[ask_k] is None or not 0 < dec[ask_k] < 1):
        return None
    arrival = d + latency
    if entry == "rest_bid":
        lim = dec[bid_k]
        if lim is None or lim <= 0:
            return None
        for j in range(i + 1, len(mk.rows)):            # order rests from d + latency; filled when the ask trades
            t = mk.times[j]                              # strictly through our bid (queue position unknown)
            if t < arrival:
                continue
            if t > d + latency + REST_WINDOW:
                return None
            r = mk.rows[j]
            if (post_arrival_quote(r, t, arrival) and r[ask_k] is not None and 0 < r[ask_k] < lim - 1e-9
                    and r[size_k] is not None and r[size_k] >= 1):
                return j, lim
        return None
    lim = {"ask": dec[ask_k], "ask+1c": dec[ask_k] + 0.01, "ask+2c": dec[ask_k] + 0.02, "any": 1.0}[entry]
    k = sc.first_fresh_from(mk.rows, mk.times, arrival, arrival + sc.FILL_WINDOW_S,
                            lambda r: post_arrival_quote(r, r["t"], arrival)
                            and r[ask_k] is not None and r[size_k] is not None)
    if k is None or mk.rows[k][ask_k] > lim + 1e-9 or mk.rows[k][size_k] < 1 or not 0 < mk.rows[k][ask_k] < 1:
        return None
    return k, mk.rows[k][ask_k]


def exit_result(mk, k, entry_px, side, latency, horizon=240):
    tf = mk.times[k]
    deadline = min(tf + horizon, sc.LAST_EXIT_S)
    decide, reason = deadline, "TIME"
    bid_k, bsz_k = sc.SIDES[side][2:]
    for j in range(k + 1, len(mk.rows)):
        t, row = mk.times[j], mk.rows[j]
        if t > deadline:
            break
        bid, size = row[bid_k], row[bsz_k]
        if not (post_arrival_quote(row, t, tf) and bid is not None and 0 < bid < 1
                and size is not None and size >= 1):
            continue
        net = sc.exit_net(bid, entry_px, mk.fm)
        if net >= EXIT[0] - 1e-9 or net <= -EXIT[1] + 1e-9:
            decide = t
            reason = "TARGET" if net >= EXIT[0] - 1e-9 else "STOP"
            break
    arrival = decide + latency
    j = sc.first_fresh_from(mk.rows, mk.times, arrival, 899.0,
                            lambda r: post_arrival_quote(r, r["t"], arrival) and r[bid_k] is not None
                            and 0 < r[bid_k] < 1 and r[bsz_k] is not None and r[bsz_k] >= 1)
    if j is None:
        out = mk.m["outcome"]
        if out not in (0, 1):
            return None
        net = sc.settle_net(out, side, entry_px, mk.fm)
        return net, 900.0, 900.0 - tf, reason + "_NO_BID_SETTLED"
    return sc.exit_net(mk.rows[j][bid_k], entry_px, mk.fm), mk.times[j], mk.times[j] - tf, reason


def signal_economics(net_by_market, signals_by_market, chronology, *, filled, resolved):
    """Net expectation includes missed signals. Unknown exits withhold economic conclusions."""
    if filled != resolved:
        return {"net_per_signal": None, "net_per_signal_ci95": [None, None],
                "market_close_max_drawdown": None}
    markets = sorted(signals_by_market, key=chronology.__getitem__)
    observations = [(net_by_market.get(ticker, (0.0, 0))[0], signals_by_market[ticker])
                    for ticker in markets]
    mean, ci = s2.boot_ci(observations)
    equity = peak = drawdown = 0.0
    for net, _ in observations:
        equity += net
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {"net_per_signal": mean, "net_per_signal_ci95": ci, "market_close_max_drawdown": drawdown}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--latencies", default="2,5,10", help="entry and exit delays in seconds")
    a = ap.parse_args()
    latencies = tuple(float(x) for x in a.latencies.split(","))
    if len(set(latencies)) != len(latencies) or not all(0 < x <= 60 for x in latencies):
        ap.error("latencies must be distinct positive delays of at most 60 seconds")
    test_first = json.load(open(a.selection))["test_first_open"]
    train_t, val_t, _ = s2.dev_markets(a.paths, test_first)
    # model for the TOP-DECILE signal set (train only)
    Xtr, ytr, val_rows = [], [], []
    for _, m in s2.development_rows(a.paths, test_first):
        if len(m["rows"]) < 100:
            continue
        mk = ev.Market(m)
        part = "train" if m["ticker"] in train_t else "validation"
        for (d, side), f in mk.feat.items():
            if f.get("ask") is None or d % GRID:
                continue
            x = s2.vec({**f, **s2.extra_features(mk, d, side)})
            if part == "train":
                fill_result = fill(mk, d, side, sc.LATENCY_S, "ask")
                if fill_result is not None:
                    k, price = fill_result
                    label = s2.target_label(exit_result(mk, k, price, side, sc.LATENCY_S), mk.times[k], 240)
                    if label is not None:
                        Xtr.append(x)
                        ytr.append(int(label))
            else:
                val_rows.append((m["ticker"], d, side, x))
    if len(set(ytr)) != 2 or not val_rows:
        raise ValueError("need both resolved development target classes and validation decisions")
    from sklearn.ensemble import HistGradientBoostingClassifier
    clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, l2_regularization=1.0,
                                         random_state=0).fit(np.array(Xtr, dtype=float), np.array(ytr))
    thr = float(np.quantile(clf.predict_proba(np.array(Xtr, dtype=float))[:, 1], 0.9))
    pv = clf.predict_proba(np.array([x for *_, x in val_rows], dtype=float))[:, 1]
    top = {(tk, d, side) for (tk, d, side, _), p in zip(val_rows, pv) if p >= thr}
    wanted = {(tk, d, side) for tk, d, side, _ in val_rows}
    # scenarios on validation
    agg, chronology = {}, {}
    for opened, m in s2.development_rows(a.paths, test_first):
        if m["ticker"] not in val_t or len(m["rows"]) < 100:
            continue
        chronology[m["ticker"]] = opened
        mk = ev.Market(m)
        for (d, side), f in mk.feat.items():
            if (m["ticker"], d, side) not in wanted:
                continue
            opp = s2.cf_hit(mk, d, side)
            for lat in latencies:
                for en in ENTRIES:
                    fl = fill(mk, d, side, lat, en)
                    execution = None if fl is None else exit_result(mk, fl[0], fl[1], side, lat)
                    res = execution[0] if execution is not None else None
                    res0 = res + sc.fee(fl[1], 1, mk.fm) if res is not None and en == "rest_bid" else None
                    for sset in ("ALL", "TOP_DECILE") if (m["ticker"], d, side) in top else ("ALL",):
                        g = agg.setdefault((sset, lat, en), {"n": 0, "opp": 0, "opp_f": 0, "non_f": 0, "per": {},
                                                             "per0": {}, "wins": 0, "filled": 0, "resolved": 0, "det": 0.0,
                                                             "by_market": {}})
                        g["n"] += 1
                        by_market = g["by_market"]
                        by_market[m["ticker"]] = by_market.get(m["ticker"], 0) + 1
                        g["opp"] += opp
                        if fl is not None:
                            g["filled"] += 1
                            g["det"] += fl[1] - f["ask"]
                            g["opp_f" if opp else "non_f"] += 1
                        if res is not None:
                            g["resolved"] += 1
                            g["wins"] += res > 0
                            s_, n_ = g["per"].get(m["ticker"], (0.0, 0))
                            g["per"][m["ticker"]] = (s_ + res, n_ + 1)
                            if res0 is not None:
                                s_, n_ = g["per0"].get(m["ticker"], (0.0, 0))
                                g["per0"][m["ticker"]] = (s_ + res0, n_ + 1)
    out = {"study": "SCALP2-E revised execution sensitivity", "latencies_s": latencies,
           "validation_markets": len(val_t), "top_decile_threshold_from_train": thr, "scenarios": []}
    for (sset, lat, en), g in sorted(agg.items()):
        mean, ci = s2.boot_ci(list(g["per"].values()))
        economics = signal_economics(g["per"], g["by_market"], chronology, filled=g["filled"], resolved=g["resolved"])
        signal_ci = economics["net_per_signal_ci95"]
        row = {"signals": sset, "latency_s": lat, "entry": en, "decisions": g["n"], "opportunities": g["opp"],
               "filled": g["filled"], "fill_rate": g["filled"] / g["n"] if g["n"] else None,
               "fill_rate_opportunities": g["opp_f"] / g["opp"] if g["opp"] else None,
               "fill_rate_non_opportunities": g["non_f"] / (g["n"] - g["opp"]) if g["n"] - g["opp"] else None,
               "resolved_fills": g["resolved"], "unresolved_fills": g["filled"] - g["resolved"],
               "net_per_resolved_fill": mean, "ci95": ci, "win_rate": g["wins"] / g["resolved"] if g["resolved"] else None,
               **economics,
               "positive_net_screen_only": bool(en != "rest_bid" and signal_ci[0] is not None and signal_ci[0] > 0),
               "mean_price_change_fill_minus_decision_ask": g["det"] / g["filled"] if g["filled"] else None}
        if en == "rest_bid":
            m0, c0 = s2.boot_ci(list(g["per0"].values()))
            row["zero_entry_fee_sensitivity_UNVERIFIED_FEE"] = {"net_per_filled_trade": m0, "ci95": c0}
        out["scenarios"].append(row)
    with open(a.out, "x") as handle:
        json.dump(out, handle, indent=1)
    for r in out["scenarios"]:
        print(f'{r["signals"]:10} lat {r["latency_s"]:4} {r["entry"]:8} dec {r["decisions"]:6} fill {r["fill_rate"]:.2f} '
              f'(opp {r["fill_rate_opportunities"] or 0:.2f} / non {r["fill_rate_non_opportunities"] or 0:.2f}) '
              f'net {r["net_per_resolved_fill"] if r["net_per_resolved_fill"] is None else round(r["net_per_resolved_fill"], 4)} '
              f'CI {[None if c is None else round(c, 4) for c in r["ci95"]]} win {r["win_rate"] and round(r["win_rate"], 2)}'
              + (f' | 0-fee {r["zero_entry_fee_sensitivity_UNVERIFIED_FEE"]["net_per_filled_trade"]}' if r["entry"] == "rest_bid" else ""))


if __name__ == "__main__":
    main()
