"""LIQ-NEUTRAL counterfactual for production AI #1 (research only; never changes a live probability).

Pre-specified before any scoring (2026-11-29 21:20Z): replay model b50b9dc30f6d664c on every settled opening record
with its frozen opening features, and compare it with the identical model where the four defective
micro_{5s,15s,30s,1m}_liquidity_withdrawal_fraction inputs are replaced by their TRAINING MEANS (z = 0, not missing).
Live values of those inputs sit at mean z of -8 to -710 against the model's own training statistics (clipped to -8),
so they act as a constant bias rather than information. No other input, weight, threshold or calibration changes.

Usage: research_liq_neutral.py --code-root DIR --artifact MODEL.json --journal DB --out OUT.json
"""
import argparse
import json
import math
import random
import sqlite3
import sys

DEFECTIVE = (
    "micro_5s_liquidity_withdrawal_fraction",
    "micro_15s_liquidity_withdrawal_fraction",
    "micro_30s_liquidity_withdrawal_fraction",
    "micro_1m_liquidity_withdrawal_fraction",
)
THRESHOLD = 0.55


def neutralize(features, means):
    out = dict(features)
    for name in DEFECTIVE:
        if name in means:
            out[name] = means[name]
    return out


def training_means(model):
    means = {}
    for comp in model.get("components", []):
        prep = comp.get("preprocessor") or {}
        for n, m in zip(prep.get("names", []), prep.get("means", [])):
            means.setdefault(n, m)
    return means


def metrics(rows, j):
    n = len(rows)
    brier = sum((r[j] - r[2]) ** 2 for r in rows) / n
    ll = -sum(r[2] * math.log(max(1e-12, r[j])) + (1 - r[2]) * math.log(max(1e-12, 1 - r[j])) for r in rows) / n
    calls = [(r[j] >= THRESHOLD) == (r[2] == 1) for r in rows
             if r[j] >= THRESHOLD or r[j] <= round(1 - THRESHOLD, 15)]
    return {"n": n, "brier": brier, "log_loss": ll, "right": sum(calls), "calls": len(calls),
            "accuracy": sum(calls) / len(calls) if calls else None, "coverage": len(calls) / n}


def paired_ci(rows, a, b, reps=2000, seed=7):
    d = [(r[b] - r[2]) ** 2 - (r[a] - r[2]) ** 2 for r in rows]
    rnd = random.Random(seed)
    n = len(d)
    boots = sorted(sum(d[rnd.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return sum(d) / n, boots[int(0.025 * reps)], boots[int(0.975 * reps) - 1]


def main():
    ap = argparse.ArgumentParser()
    for k in ("--code-root", "--artifact", "--journal", "--out"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    sys.path.insert(0, a.code_root)
    from src.signals_display import opening_models as om

    art = json.load(open(a.artifact))
    model, model_id = art["model"], art["model_id"]
    means = training_means(model)
    db = sqlite3.connect(f"file:{a.journal}?mode=ro", uri=True, timeout=5)
    q = ("SELECT b.ticker, b.up, b.payload, o.outcome, b.cutoff FROM btc_engine_opening b "
         "JOIN forecast_outcomes o ON o.ticker = b.ticker AND o.origin = 'official' "
         "WHERE b.mode = 'PUBLIC MARKET DATA' ORDER BY b.cutoff")
    rows, skipped, max_err = [], {}, 0.0
    for ticker, up, payload, y, cutoff in db.execute(q):
        p = json.loads(payload)
        f = (p.get("frozen_features") or {}).get("values")
        bp = p.get("baseline_probability_up")
        why = None
        if not str(p.get("model", "")).endswith(model_id):
            why = "other_model"
        elif not isinstance(f, dict) or not isinstance(bp, (int, float)):
            why = "no_features"
        elif not isinstance(up, (int, float)) or not math.isfinite(up) or y not in (0, 1):
            why = "no_probability_or_outcome"
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        replay = om.predict(model, f, baseline_probability=bp)
        max_err = max(max_err, abs(replay - up))
        alt = om.predict(model, neutralize(f, means), baseline_probability=bp)
        rows.append((ticker, cutoff, y, up, alt))
    diff = paired_ci(rows, 3, 4)
    shift = [r[4] - r[3] for r in rows]
    flips = sum(1 for r in rows if (r[3] >= THRESHOLD, r[3] <= 1 - THRESHOLD) != (r[4] >= THRESHOLD, r[4] <= 1 - THRESHOLD))
    out = {"kind": "RESEARCH - retrospective replay of logged opening records; not prospective",
           "model_id": model_id, "rows": len(rows), "skipped": skipped, "replay_max_abs_error": max_err,
           "first": rows[0][1] if rows else None, "last": rows[-1][1] if rows else None,
           "production": metrics(rows, 3), "liq_neutral": metrics(rows, 4),
           "paired_brier_diff_alt_minus_prod": {"mean": diff[0], "ci95": [diff[1], diff[2]]},
           "mean_probability_shift": sum(shift) / len(shift), "mean_abs_shift": sum(map(abs, shift)) / len(shift),
           "call_changes": flips}
    with open(a.out, "w") as fh:
        json.dump(out, fh, indent=1)
    with open(a.out + ".rows.json", "w") as fh:
        json.dump(rows, fh)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
