"""SCALP2-D adaptive HOLD/EXIT (registered in research_artifacts/scalp2/spec.json; development markets only).

Entries: every filled decision (30 s grid, both sides) of the SCALP1 development markets.
Base policy: +5c / -10c net / 240 s (hard stop and time limit always apply, also to the adaptive policy).
Continuation model (fitted on TRAIN steps): predicts the final net of continuing with the base policy from the
current state. Adaptive rule: at a 10 s step, SELL if the executable bid now (net of fees) exceeds the predicted
continuation value + margin (margin fixed at 0, not tuned); the sale fills at the first bid >= 2 s later.
Compared on VALIDATION with the base policy on the SAME entries, paired by market (bootstrap CI).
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

BASE = ("grid", 0.05, 0.10, 240)
STEP = 10.0
DECISION_EVERY = 30.0


def state_vec(mk, d, side, t_now, entry, net_now):
    f = mk.features_at(t_now, side)
    x = s2.vec({**f, **s2.extra_features(mk, t_now, side)})
    return x + [net_now, t_now - d, 900 - t_now, entry]


def trades(mk):
    """For each filled entry: base outcome and the list of (step time, state vector, sell-now net)."""
    out = []
    for (d, side), fill in mk.fill.items():
        if fill is None or d % DECISION_EVERY:
            continue
        base = mk.exit(d, side, BASE, "S0_ALL")
        if base is None:
            continue
        b_net, b_texit, b_hold, b_reason = base
        k, entry = fill
        tf = mk.times[k]
        steps = []
        path = mk.path(d, side)
        t = tf + STEP
        while t < min(tf + BASE[3], sc.LAST_EXIT_S, b_texit - sc.LATENCY_S):
            cur = [v for tt, v in path if tt + tf <= t]
            if cur:
                steps.append((t, state_vec(mk, d, side, t, entry, cur[-1]), cur[-1]))
            t += STEP
        out.append({"d": d, "side": side, "base_net": b_net, "steps": steps, "entry": entry})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    test_first = json.load(open(a.selection))["test_first_open"]
    train_t, val_t, _ = s2.dev_markets(a.paths, test_first)
    data = {"train": [], "validation": []}
    markets = {}
    for m in sc.load(a.paths):
        if m["opens_at"] >= test_first or len(m["rows"]) < 100:
            continue                                     # SCALP1 TEST markets are never processed
        part = "train" if m["ticker"] in train_t else "validation"
        mk = ev.Market(m)
        for tr in trades(mk):
            tr["ticker"] = m["ticker"]
            data[part].append(tr)
        if part == "validation":
            markets[m["ticker"]] = m                     # kept to execute adaptive sells (validation only)
    from sklearn.ensemble import HistGradientBoostingRegressor
    X = np.array([x for tr in data["train"] for _, x, _ in tr["steps"]], dtype=float)
    y = np.array([tr["base_net"] for tr in data["train"] for _ in tr["steps"]])
    reg = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, l2_regularization=1.0,
                                        random_state=0).fit(X, y)
    per = {}
    exits = 0
    hold_through_dip = {"dips": 0, "held": 0}
    for tr in data["validation"]:
        adaptive = tr["base_net"]
        mk = None
        for t, x, net_now in tr["steps"]:
            v = float(reg.predict(np.array([x]))[0])
            if net_now < -0.03:
                hold_through_dip["dips"] += 1
                hold_through_dip["held"] += net_now <= v
            if net_now > v:
                mk = mk or ev.Market(markets[tr["ticker"]])
                sold = sc.sell_at(mk.rows, mk.times, t, tr["side"], tr["entry"], mk.fm)
                if sold is not None:
                    adaptive = sold[1]
                    exits += 1
                break
        s_a, s_b, n = per.get(tr["ticker"], (0.0, 0.0, 0))
        per[tr["ticker"]] = (s_a + adaptive, s_b + tr["base_net"], n + 1)
    tick = list(per)
    A = np.array([per[t][0] for t in tick])
    B = np.array([per[t][1] for t in tick])
    N = np.array([per[t][2] for t in tick])
    rng = np.random.default_rng(5)
    idx = rng.integers(0, len(tick), (2000, len(tick)))
    diff = (A[idx].sum(1) - B[idx].sum(1)) / N[idx].sum(1)
    adp = A[idx].sum(1) / N[idx].sum(1)
    rep = {"train_trades": len(data["train"]), "train_steps": int(len(y)), "validation_trades": int(N.sum()),
           "validation_markets": len(tick), "base_policy": BASE,
           "validation_base_net_per_trade": float(B.sum() / N.sum()),
           "validation_adaptive_net_per_trade": float(A.sum() / N.sum()),
           "adaptive_ci95": [float(np.percentile(adp, 2.5)), float(np.percentile(adp, 97.5))],
           "adaptive_minus_base_per_trade": float((A.sum() - B.sum()) / N.sum()),
           "adaptive_minus_base_ci95": [float(np.percentile(diff, 2.5)), float(np.percentile(diff, 97.5))],
           "adaptive_early_exits": exits,
           "dip_steps_below_minus3c": hold_through_dip["dips"],
           "dip_steps_where_model_said_hold": hold_through_dip["held"]}
    json.dump(rep, open(a.out, "w"), indent=1)
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
