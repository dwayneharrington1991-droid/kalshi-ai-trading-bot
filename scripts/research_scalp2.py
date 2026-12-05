"""SCALP2 (research only; registered in research_artifacts/scalp2/spec.json before any computation).

Reads ONLY the SCALP1 development markets (opens before the SCALP1 TEST start); inner chronological split
TRAIN (first 2/3) / VALIDATION (last 1/3). Uses the SCALP1 causal fill/exit rules (research_scalp*).

  python research_scalp2.py --paths paths.jsonl.gz --selection selection_dev.json --out report.json
"""
import argparse
import json
import math
import random
import sys
from datetime import timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_scalp_eval as ev  # noqa: E402

HORIZONS = (30, 60, 120, 240)
T_NET, S_NET = 0.05, 0.10
STEP_S = 10.0


def side_mid(r, side):
    a, b = r[sc.SIDES[side][0]], r[sc.SIDES[side][2]]
    return None if a is None or b is None else (a + b) / 2


def row_at(mk, t):
    i = sc.last_at_or_before(mk.times, t)
    return mk.rows[i] if i >= 0 else None


def extra_features(mk, d, side):
    """Contract-price momentum (causal: rows at/before d)."""
    now = row_at(mk, d)
    out = {}
    m_now = side_mid(now, side) if now else None
    for lb in (5, 15, 60):
        r = row_at(mk, d - lb)
        m = side_mid(r, side) if r else None
        out[f"cmom{lb}"] = None if m is None or m_now is None else m_now - m
    r5 = row_at(mk, d - 5)
    a_now = now[sc.SIDES[side][0]] if now else None
    a5 = r5[sc.SIDES[side][0]] if r5 else None
    out["ask_chg5"] = None if a_now is None or a5 is None else a_now - a5
    out["secs_left"] = 900 - d
    return out


FEATS = ("elapsed", "ask", "spread", "sigma", "fair", "z", "edge", "ret15", "ret30", "ret60", "ret120", "qmom30",
         "engine_edge", "touch_imb", "cmom5", "cmom15", "cmom60", "ask_chg5", "secs_left") + sc.FEATURES


def vec(f):
    return [np.nan if f.get(k) is None else float(f[k]) for k in FEATS]


def development_rows(paths, test_first):
    cutoff = sc.ts(test_first)
    if cutoff.utcoffset() is None:
        raise ValueError("SCALP1 test boundary requires an explicit timezone")
    for market in sc.load(paths):
        opened = sc.ts(market["opens_at"])
        if opened.utcoffset() is None:
            raise ValueError("development opening requires an explicit timezone")
        if opened < cutoff:
            expected_close = opened + timedelta(minutes=15)
            if market.get("closes_at") and sc.ts(market["closes_at"]) != expected_close:
                raise ValueError("development contract close does not match its 15-minute window")
            if expected_close > cutoff:
                raise ValueError("development market overlapping the protected test boundary")
            yield opened, market


def dev_markets(paths, test_first):
    heads = sorted((opened, market["ticker"]) for opened, market in development_rows(paths, test_first))
    if len({t for _, t in heads}) != len(heads) or len({op for op, _ in heads}) != len(heads):
        raise ValueError("duplicate development market or opening")
    if any((right - left).total_seconds() < 900 for (left, _), (right, _) in zip(heads, heads[1:])):
        raise ValueError("overlapping development contracts")
    if len(heads) < 2:
        raise ValueError("need at least two development markets")
    cut = int(len(heads) * 2 / 3)
    return {t for _, t in heads[:cut]}, {t for _, t in heads[cut:]}, heads[cut][0].astimezone(timezone.utc).isoformat()


def decompose(mk, tr, side):
    """Exact additive decomposition of one SCALP1 trade (see spec A)."""
    d = tr["d"]
    dec = row_at(mk, d)
    k, fill = mk.fill[(d, side)]
    dec_ask, dec_bid = dec[sc.SIDES[side][0]], dec[sc.SIDES[side][2]]
    dec_mid = (dec_ask + dec_bid) / 2
    t_exit = tr["exit_time"]
    out = {"entry_half_spread": dec_ask - dec_mid, "latency_slip": fill - dec_ask,
           "fees": None, "mid_move": None, "exit_half_spread": None}
    if tr["reason"].startswith("SETTLE") or tr["reason"].endswith("SETTLED"):
        pay = tr["net"] + fill + sc.fee(fill, 1, mk.fm)
        out.update(fees=sc.fee(fill, 1, mk.fm), mid_move=pay - dec_mid, exit_half_spread=0.0)
    else:
        xr = row_at(mk, t_exit)
        xb, xa = xr[sc.SIDES[side][2]], xr[sc.SIDES[side][0]]
        xmid = (xb + xa) / 2 if xa is not None else xb
        out.update(fees=sc.fee(fill, 1, mk.fm) + sc.fee(xb, 1, mk.fm), mid_move=xmid - dec_mid,
                   exit_half_spread=xmid - xb)
    path = [v for t, v in mk.path(d, side) if t <= tr["hold"]]
    out["exit_gap"] = (max(path) - tr["net"]) if path else 0.0
    mids = [side_mid(mk.rows[j], side) for j in range(k, len(mk.rows)) if mk.times[j] <= t_exit]
    out["false_signal"] = not any(m is not None and m > dec_mid + 1e-9 for m in mids)
    out["residual"] = tr["net"] - (out["mid_move"] - out["entry_half_spread"] - out["exit_half_spread"]
                                   - out["latency_slip"] - out["fees"])
    return out


def cf_hit(mk, d, side, target=T_NET, stop=S_NET, horizon=120):
    """Counterfactual (spec B): entry at the DECISION ask with no latency, exits at observed executable bids."""
    i = sc.last_at_or_before(mk.times, d)
    a = mk.rows[i][sc.SIDES[side][0]]
    bid_k, bsz_k = sc.SIDES[side][2], sc.SIDES[side][3]
    for j in range(i + 1, len(mk.rows)):
        t = mk.times[j]
        if t > min(d + horizon, sc.LAST_EXIT_S):
            break
        r = mk.rows[j]
        if sc.fresh(r) and r[bid_k] is not None and r[bsz_k] is not None and r[bsz_k] >= 1:
            net = sc.exit_net(r[bid_k], a, mk.fm)
            if net >= target - 1e-9:
                return True
            if net <= -stop + 1e-9:
                return False
    return False


def target_label(exit_result, filled_at, horizon):
    if exit_result is None:
        return None
    net, executed_at, _, reason = exit_result
    return reason == "TARGET" and executed_at <= filled_at + horizon and net >= T_NET - 1e-9


def calibration_deciles(probabilities, outcomes):
    cuts = np.quantile(probabilities, np.linspace(0, 1, 11))[1:-1]
    bins = np.searchsorted(cuts, probabilities, side="left")
    return [[float(probabilities[m].mean()), float(outcomes[m].mean()), int(m.sum())]
            for b in np.unique(bins) if (m := bins == b).any()]


def past_only_folds(groups, opens, splits=5):
    markets = sorted(set(groups), key=lambda key: (opens[key], key))
    for validation in np.array_split(markets, splits + 1)[1:]:
        if not len(validation):
            continue
        boundary = opens[validation[0]]
        earlier = [market for market in markets if opens[market] + 900 < boundary]
        if earlier:
            yield np.flatnonzero(np.isin(groups, earlier)), np.flatnonzero(np.isin(groups, validation))


def boot_ci(per_market, reps=2000, seed=11):
    """per_market: list of (sum_net, n). Mean per trade with 95% CI resampling markets."""
    per_market = [x for x in per_market if x[1]]
    if not per_market:
        return None, [None, None]
    rng = random.Random(seed)
    tot = sum(a for a, _ in per_market) / sum(b for _, b in per_market)
    bs = []
    for _ in range(reps):
        s = n = 0
        for _ in range(len(per_market)):
            a, b = per_market[rng.randrange(len(per_market))]
            s += a
            n += b
        bs.append(s / n)
    bs.sort()
    return tot, [bs[int(0.025 * reps)], bs[int(0.975 * reps) - 1]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    sel = json.load(open(a.selection))
    test_first = sel["test_first_open"]
    train_t, val_t, val_first = dev_markets(a.paths, test_first)
    scalp_sel = sel["selection"]
    report = {"train_markets": len(train_t), "validation_markets": len(val_t), "validation_first_open": val_first,
              "scalp1_test_first_open_never_read": test_first}

    A = {}            # (strategy, mode, part) -> list of decomposition dicts
    B = {}            # part -> counters
    samples = {"train": [], "validation": []}     # (ticker, X, {H: (filled, label, net)})
    train_opens = {}
    for opened, m in development_rows(a.paths, test_first):
        if len(m["rows"]) < 100:
            continue
        part = "train" if m["ticker"] in train_t else "validation"
        if part == "train":
            train_opens[m["ticker"]] = opened.timestamp()
        mk = ev.Market(m)
        # A: decomposition of every frozen SCALP1 selection
        for b in scalp_sel:
            trades, _, _ = ev.replay(mk, b["strategy"], b["param"], tuple(b["policy"]))
            for tr in trades:
                A.setdefault((b["strategy"], b["mode"], part), []).append({**decompose(mk, tr, tr["side"]),
                                                                           "net": tr["net"], "ticker": m["ticker"]})
        # B + C samples
        bb = B.setdefault(part, {"opps": 0, "opps_filled": 0, "non_opps": 0, "non_opps_filled": 0,
                                 "opps_filled_net": [], "opps_missed": 0})
        for (d, side), f in mk.feat.items():
            if f.get("ask") is None:
                continue
            opp = cf_hit(mk, d, side)
            filled = mk.fill[(d, side)] is not None
            if opp:
                bb["opps"] += 1
                bb["opps_filled"] += filled
                bb["opps_missed"] += not filled
            else:
                bb["non_opps"] += 1
                bb["non_opps_filled"] += filled
            labels = {}
            for h in HORIZONS:
                if filled:
                    res = mk.exit(d, side, ("grid", T_NET, S_NET, h), "S0_ALL")
                    fill_time = mk.times[mk.fill[(d, side)][0]]
                    labels[h] = (True, target_label(res, fill_time, h), None if res is None else res[0])
                else:
                    labels[h] = (False, None, 0.0)
            if opp and filled and labels[120][2] is not None:
                bb["opps_filled_net"].append(labels[120][2])
            samples[part].append((m["ticker"], vec({**f, **extra_features(mk, d, side)}), labels))

    # ---------------------------------------------------------------- A summary
    outA = {}
    for (s, mode, part), rows in sorted(A.items()):
        n = len(rows)
        mean = lambda k: sum(r[k] for r in rows) / n
        outA[f"{s}|{mode}|{part}"] = {"trades": n, "net": mean("net"), "mid_move": mean("mid_move"),
                                      "entry_half_spread": mean("entry_half_spread"),
                                      "exit_half_spread": mean("exit_half_spread"),
                                      "latency_slip": mean("latency_slip"), "fees": mean("fees"),
                                      "exit_gap_best_minus_realised": mean("exit_gap"),
                                      "false_signal_share": sum(r["false_signal"] for r in rows) / n,
                                      "max_abs_residual": max(abs(r["residual"]) for r in rows)}
    report["A_loss_decomposition"] = outA
    # ---------------------------------------------------------------- B summary
    report["B_opportunities_vs_fills"] = {
        part: {"opportunities": v["opps"], "fill_rate_opportunities": v["opps_filled"] / max(1, v["opps"]),
               "fill_rate_non_opportunities": v["non_opps_filled"] / max(1, v["non_opps"]),
               "filled_opportunity_realised_net_mean": (sum(v["opps_filled_net"]) / len(v["opps_filled_net"])
                                                        if v["opps_filled_net"] else None),
               "filled_opportunity_realised_target_share": None}
        for part, v in B.items()}

    # ---------------------------------------------------------------- C target-hit models
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
    def mats(part, h, filled_only=True):
        rows = [(tk, x, lab[h]) for tk, x, lab in samples[part]
                if not filled_only or (lab[h][0] and lab[h][1] is not None)]
        X = np.array([x for _, x, _ in rows], dtype=float)
        y = np.array([1 if l[1] else 0 for _, _, l in rows])
        net = np.array([l[2] if l[2] is not None else np.nan for _, _, l in rows])
        g = np.array([tk for tk, _, _ in rows])
        return X, y, net, g

    def logit_X(X, mu=None, sd=None):
        miss = np.isnan(X).astype(float)
        Z = np.where(np.isnan(X), 0.0, X)
        if mu is None:
            mu, sd = Z.mean(0), Z.std(0) + 1e-9
        return np.hstack([(Z - mu) / sd, miss]), mu, sd

    outC = {}
    for h in HORIZONS:
        Xtr, ytr, ntr, gtr = mats("train", h)
        Xva, yva, nva, gva = mats("validation", h)
        res = {"train_filled": int(len(ytr)), "validation_filled": int(len(yva)),
               "filled_without_resolved_outcome": {
                   part: sum(lab[h][0] and lab[h][1] is None for _, _, lab in rows)
                   for part, rows in samples.items()},
               "base_rate_train": float(ytr.mean()) if len(ytr) else None,
               "base_rate_validation": float(yva.mean()) if len(yva) else None}
        if len(np.unique(ytr)) != 2 or not len(yva):
            outC[str(h)] = {**res, "status": "INSUFFICIENT_OUTCOMES"}
            continue
        Ltr, mu, sd = logit_X(Xtr)
        Lva, _, _ = logit_X(Xva, mu, sd)
        models = {"logistic": LogisticRegression(C=0.5, max_iter=2000).fit(Ltr, ytr),
                  "hgb": HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                                        l2_regularization=1.0, random_state=0).fit(Xtr, ytr)}
        for name, mdl in models.items():
            p = mdl.predict_proba(Lva if name == "logistic" else Xva)[:, 1]
            dec = np.quantile(p, 0.9)
            top = p >= dec
            auc = float(roc_auc_score(yva, p)) if len(np.unique(yva)) == 2 else None
            res[name] = {"auc": auc, "brier": float(brier_score_loss(yva, p)),
                         "brier_base_rate": float(brier_score_loss(yva, np.full_like(p, ytr.mean()))),
                         "log_loss": float(log_loss(yva, p, labels=[0, 1])),
                         "top_decile_hit_rate": float(yva[top].mean()),
                         "top_decile_net_mean": float(nva[top].mean()),
                         "calibration_deciles": calibration_deciles(p, yva)}
        # EV entry rule: regressor on net (filled trades), threshold from out-of-fold TRAIN predictions only
        oof = np.full(len(ntr), np.nan)
        for tri, tei in past_only_folds(gtr, train_opens):
            oof[tei] = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                                     l2_regularization=1.0, random_state=0).fit(
                Xtr[tri], ntr[tri]).predict(Xtr[tei])
        best_m, best_v = None, -1e9
        for mth in (0.0, 0.005, 0.01, 0.02, 0.03, 0.05):
            sel_ = oof > mth
            if sel_.sum() >= 200 and ntr[sel_].mean() > best_v:
                best_m, best_v = mth, float(ntr[sel_].mean())
        reg = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=15,
                                            l2_regularization=1.0, random_state=0).fit(Xtr, ntr)
        # apply to ALL validation decisions (unfilled -> missed, 0 net) so missed fills are counted
        XvaA, _, nvaA, gvaA = mats("validation", h, filled_only=False)
        filledA = np.array([lab[h][0] for _, _, lab in samples["validation"]])
        pr = reg.predict(XvaA)
        res["ev_rule"] = {"threshold_from_train_oof": best_m, "train_oof_net_per_trade": best_v if best_m is not None else None}
        if best_m is not None:
            pick = pr > best_m
            resolved = filledA & np.isfinite(nvaA)
            per = {}
            for tk, chosen, fl, nt in zip(gvaA, pick, resolved, nvaA):
                if chosen and fl:
                    s_, n_ = per.get(tk, (0.0, 0))
                    per[tk] = (s_ + nt, n_ + 1)
            mean, ci = boot_ci(list(per.values()))
            res["ev_rule"].update({"validation_signals": int(pick.sum()), "validation_filled": int((pick & filledA).sum()),
                                   "validation_filled_outcome_unknown": int((pick & filledA & ~resolved).sum()),
                                   "validation_net_per_filled_trade": mean, "ci95": ci,
                                   "validation_win_rate": float((nvaA[pick & resolved] > 0).mean()) if (pick & resolved).any() else None})
            allf = {}
            for tk, fl, nt in zip(gvaA, resolved, nvaA):
                if fl:
                    s_, n_ = allf.get(tk, (0.0, 0))
                    allf[tk] = (s_ + nt, n_ + 1)
            res["ev_rule"]["baseline_all_filled_net_per_trade"] = boot_ci(list(allf.values()))[0]
        outC[str(h)] = res
    report["C_target_hit_model"] = outC
    with open(a.out, "x") as handle:
        json.dump(report, handle, indent=1, default=float)
    print(json.dumps({k: report[k] for k in ("train_markets", "validation_markets")}))


if __name__ == "__main__":
    main()
