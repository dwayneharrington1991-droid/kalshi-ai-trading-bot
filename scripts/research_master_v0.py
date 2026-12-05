"""MASTER AI v0: trained stacker over the live shadow engines (research; shadow only; never sends or trades).

Data: master_shadow.jsonl rows (one per ~30 s per market, both contract sides, 4 engine scores: tox, chart2, mom,
flow, plus agreement statistics and the executable bid/ask). Labels are kept SEPARATE (never one vote):
  * settle  - the contract side settles at $1 (official Kalshi result; yes = UP);
  * hit5    - a later recorded executable bid of the same side reaches +5c AFTER FEES from the row's ask within
              min(300 s, close - 10 s) (lower bound: rows are ~30 s apart);
  * value   - after-fee net of that scalp: at the first hit, else at the last recorded bid in the window.
Cohorts (registered 2026-12-05 07:10Z, chronological by row time; the Dec 3-4 protected forward window is EXCLUDED):
  dev  : 2026-12-02 19:00Z - 2026-12-03 00:00Z  and  2026-12-05 00:00Z - 04:00Z
  calib: 2026-12-05 04:00Z - 05:30Z
  valid: 2026-12-05 05:30Z - 07:10Z
  prospective (untouched, reserved): 2026-12-05 07:15Z - 2026-12-07 00:00Z
Models: L2 logistic stack (engine scores + agreement + regime: secs_left, ask, momentum), engine-family ablations,
single-engine and market-price baselines; Platt calibration fitted on calib only; scored once on valid.
Usage: research_master_v0.py ROWS.jsonl OUTCOMES.json OUT.json"""
import json
import math
import sys
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
import research_scalp as sc  # noqa: E402

U = lambda *a: datetime(*a, tzinfo=timezone.utc).timestamp()  # noqa: E731
COHORTS = {"dev": [(U(2026, 12, 2, 19), U(2026, 12, 3)), (U(2026, 12, 5), U(2026, 12, 5, 4))],
           "calib": [(U(2026, 12, 5, 4), U(2026, 12, 5, 5, 30))],
           "valid": [(U(2026, 12, 5, 5, 30), U(2026, 12, 5, 7, 10))]}
PROTECTED = (U(2026, 12, 3), U(2026, 12, 5))
ENGINES = ("tox", "chart2", "mom", "flow")
OBJ = 0.05


def cohort(ts):
    if PROTECTED[0] <= ts < PROTECTED[1]:
        return "protected"
    return next((k for k, spans in COHORTS.items() if any(a <= ts < b for a, b in spans)), None)


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def build(rows, outcomes):
    by_t = {}
    for r in rows:
        by_t.setdefault(r["ticker"], []).append(r)
    data = []
    for tk, rs in by_t.items():
        rs.sort(key=lambda r: r["ts"])
        for i, r in enumerate(rs):
            c = cohort(r["ts"])
            if c in (None, "protected") or not r.get("quote_fresh") or tk not in outcomes:
                continue
            close = r["ts"] + r["secs_left"]
            for side in ("UP", "DOWN"):
                s = r["sides"].get(side) or {}
                sc_ = s.get("scores") or {}
                ask, ag = s.get("ask"), s.get("agreement") or {}
                if ask is None or not 0 < ask < 1 or any(sc_.get(e) is None for e in ENGINES):
                    continue
                end = min(r["ts"] + 300, close - 10)
                path = [q["sides"][side].get("bid") for q in rs[i + 1:] if q["ts"] <= end and q.get("quote_fresh")
                        and q["sides"].get(side, {}).get("bid") is not None]
                if not path:
                    continue
                hit = next((b for b in path if sc.exit_net(b, ask, 1.0) >= OBJ - 1e-9), None)
                value = sc.exit_net(hit if hit is not None else path[-1], ask, 1.0)
                x = [logit(sc_[e]) for e in ENGINES] + [ag.get("mean_logit", 0.0), ag.get("disagreement", 0.0),
                                                        1.0 if ag.get("unanimous") else 0.0, r["secs_left"] / 900,
                                                        logit(ask), (s.get("mom_cents") or 0) / 100,
                                                        s.get("flow60") or 0.0]
                data.append({"c": c, "tk": tk, "side": side, "ask": ask, "x": x,
                             "settle": int(outcomes[tk] == side), "hit5": int(hit is not None), "value": value})
    return data


NAMES = [f"l_{e}" for e in ENGINES] + ["mean_logit", "disagreement", "unanimous", "secs_left", "l_ask", "mom", "flow60"]
FAMILIES = {"all": NAMES, "no_tox": [n for n in NAMES if n != "l_tox"], "no_chart2": [n for n in NAMES if n != "l_chart2"],
            "no_mom": [n for n in NAMES if n not in ("l_mom", "mom")], "no_flow": [n for n in NAMES if n not in ("l_flow", "flow60")],
            "engines_only": [f"l_{e}" for e in ENGINES], "market_only": ["l_ask", "secs_left"]}


def ll(y, p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def fit_eval(D, label, cols, C=0.3):
    try:
        from sklearn.linear_model import LogisticRegression
    except ImportError:
        return None
    idx = [NAMES.index(n) for n in cols]
    X = {k: np.array([[d["x"][i] for i in idx] for d in D[k]]) for k in D}
    y = {k: np.array([d[label] for d in D[k]]) for k in D}
    if len(set(y["dev"])) < 2:
        return None
    m = LogisticRegression(C=C, max_iter=2000).fit(X["dev"], y["dev"])
    raw = {k: m.decision_function(X[k]) for k in D}
    cal = LogisticRegression(C=1e6, max_iter=2000).fit(raw["calib"].reshape(-1, 1), y["calib"]) \
        if len(set(y["calib"])) == 2 else None
    p = cal.predict_proba(raw["valid"].reshape(-1, 1))[:, 1] if cal else 1 / (1 + np.exp(-raw["valid"]))
    art = {"cols": cols, "coef": m.coef_[0].tolist(), "intercept": float(m.intercept_[0]),
           "cal": [float(cal.coef_[0][0]), float(cal.intercept_[0])] if cal else [1.0, 0.0]}
    return {"artifact": art, "valid_logloss": round(ll(y["valid"], p), 4), "valid_base_logloss": round(ll(y["valid"], np.full(len(p), y["dev"].mean())), 4),
            "valid_brier": round(float(np.mean((p - y["valid"]) ** 2)), 4), "coef": dict(zip(cols, np.round(m.coef_[0], 3).tolist())),
            "p_valid": p}


def main(rows_path, out_path_outcomes, out_path):
    rows = [json.loads(line) for line in open(rows_path)]
    outcomes = json.load(open(out_path_outcomes))
    data = build(rows, outcomes)
    D = {k: [d for d in data if d["c"] == k] for k in ("dev", "calib", "valid")}
    rep = {"registered": "2026-12-05T07:10Z", "objective_net": OBJ,
           "counts": {k: {"rows": len(v), "markets": len({d["tk"] for d in v}), "settle_rate": round(np.mean([d["settle"] for d in v]), 3) if v else None,
                          "hit5_rate": round(np.mean([d["hit5"] for d in v]), 3) if v else None} for k, v in D.items()},
           "protected_rows_excluded": sum(1 for r in rows if cohort(r["ts"]) == "protected")}
    yv_settle = np.array([d["settle"] for d in D["valid"]])
    rep["baselines"] = {"settle_market_ask_logloss": round(ll(yv_settle, np.array([d["ask"] for d in D["valid"]])), 4)}
    for e in ENGINES:
        rep["baselines"][f"settle_{e}_raw_logloss"] = round(ll(yv_settle, np.array([1 / (1 + math.exp(-d["x"][ENGINES.index(e)])) for d in D["valid"]])), 4)
    rep["models"] = {}
    for label in ("settle", "hit5"):
        for fam, cols in FAMILIES.items():
            r = fit_eval(D, label, cols)
            if r is None:
                continue
            p = r.pop("p_valid")
            art = r.pop("artifact")
            if fam == "all":
                rep.setdefault("artifact", {"version": "master-v0", "names": NAMES, "objective_net": OBJ,
                                            "label": "research shadow only; not validated", "heads": {}})["heads"][label] = art
            if label == "hit5" and fam == "all":     # after-fee value of acting only on confident MASTER entries
                v = np.array([d["value"] for d in D["valid"]])
                ok = np.array([0.20 <= d["ask"] <= 0.70 for d in D["valid"]])
                for thr in (0.5, 0.6, 0.7):
                    sel = (p >= thr) & ok
                    r[f"act_p>={thr}"] = {"n": int(sel.sum()), "markets": len({d["tk"] for d, s in zip(D["valid"], sel) if s}),
                                          "net_c": round(100 * float(v[sel].mean()), 2) if sel.any() else None,
                                          "profitable_pct": round(100 * float((v[sel] > 0).mean()), 1) if sel.any() else None}
                r["all_entries_20_70"] = {"n": int(ok.sum()), "net_c": round(100 * float(v[ok].mean()), 2) if ok.any() else None}
            rep["models"][f"{label}|{fam}"] = r
    json.dump(rep, open(out_path, "w"), indent=1)
    if len(sys.argv) > 4:
        json.dump(rep["artifact"], open(sys.argv[4], "w"), indent=1, sort_keys=True)
    print(json.dumps(rep, indent=1)[:6000])


if __name__ == "__main__":
    main(*sys.argv[1:4])
