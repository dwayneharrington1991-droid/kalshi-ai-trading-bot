"""Prospective ablation for the master decision layer (research only).

Reads master_shadow.jsonl (8770 shadow recorder, 30 s grid). Labels each (row, contract) with the executable bid
direction at +h (h in 120/180/240/300 s): bid in the grid row of the same market at t+h (within 5 s), UP/DOWN/FLAT.
Then compares, on the SAME rows, each engine alone vs combinations:
  single engines: tox, chart2, mom, flow (call = sign(score - 0.5), confidence = |score - 0.5|)
  agreement filters: unanimous (>= 2 engines live), unanimous among 3+, majority
  blends: mean logit (uncalibrated); logistic stack fit on the first half by time, scored on the second half
Accuracy at matched coverage (top 40% confidence on that subset) and Brier for the stack. Combination value is only
claimed if its accuracy beats the best single engine on the later half with a market-clustered CI above zero.
"""
import argparse
import json
import math
import random
from collections import defaultdict

ENGINES = ("tox", "chart2", "mom", "flow")
HS = (120, 180, 240, 300)


def load(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    by = defaultdict(dict)
    for r in rows:
        by[r["ticker"]][round(r["t"] / 30) * 30] = r
    return rows, by


def label(by, r, side, h):
    fut = by[r["ticker"]].get(round(r["t"] / 30) * 30 + h)
    if fut is None or abs(fut["t"] - r["t"] - h) > 5:
        return None
    b0, b1 = r["sides"][side]["bid"], fut["sides"][side]["bid"]
    if b0 is None or b1 is None:
        return None
    return "UP" if b1 > b0 + 1e-9 else "DOWN" if b1 < b0 - 1e-9 else "FLAT"


def acc_at_coverage(items, cov=0.4):
    """items: [(confidence, call, label, ticker)], labels FLAT excluded from accuracy (counted as no-move)."""
    items = [x for x in items if x[2] in ("UP", "DOWN") and x[1] is not None]
    if not items:
        return None
    items.sort(key=lambda x: -x[0])
    top = items[:max(1, int(len(items) * cov))]
    c = sum(1 for x in top if x[1] == x[2])
    return {"accuracy": round(c / len(top), 3), "calls": len(top), "markets": len({x[3] for x in top})}


def logit(p):
    p = min(0.999, max(0.001, p))
    return math.log(p / (1 - p))


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def fit_stack(X, y, iters=600, lr=0.3, l2=1.0):
    k = len(X[0])
    w, b = [0.0] * k, 0.0
    n = len(X)
    for _ in range(iters):
        g, gb = [0.0] * k, 0.0
        for x, t in zip(X, y):
            p = 1 / (1 + math.exp(-max(-35, min(35, b + sum(a * c for a, c in zip(w, x))))))
            for j in range(k):
                g[j] += (p - t) * x[j]
            gb += p - t
        w = [w[j] - lr * (g[j] + l2 * w[j]) / n for j in range(k)]
        b -= lr * gb / n
    return lambda x: 1 / (1 + math.exp(-max(-35, min(35, b + sum(a * c for a, c in zip(w, x))))))


def fit_platt(probabilities, y, iters=600, lr=0.05, l2=0.01):
    """Fit a 1-D logistic calibration map on a separate chronological calibration slice."""
    xs = [logit(p) for p in probabilities]
    slope, intercept = 1.0, 0.0
    n = len(xs)
    for _ in range(iters):
        gs = l2 * slope
        gi = 0.0
        for x, target in zip(xs, y):
            p = 1 / (1 + math.exp(-max(-35, min(35, slope * x + intercept))))
            gs += (p - target) * x
            gi += p - target
        slope -= lr * gs / n
        intercept -= lr * gi / n

    def calibrate(p):
        z = slope * logit(p) + intercept
        return 1 / (1 + math.exp(-max(-35, min(35, z))))

    return calibrate


def chronological_slices(data, horizon, train_fraction=0.5, calibration_fraction=0.25):
    """Split by unique decision times and purge labels that could cross either time boundary."""
    times = sorted({d[0]["ts"] for d in data})
    if len(times) < 4:
        return [], [], []
    train_end = times[min(len(times) - 1, int(len(times) * train_fraction))]
    calibration_end = times[min(len(times) - 1, int(len(times) * (train_fraction + calibration_fraction)))]
    embargo = horizon + 5
    train = [d for d in data if d[0]["ts"] + embargo < train_end]
    calibration = [d for d in data if train_end <= d[0]["ts"] and d[0]["ts"] + embargo < calibration_end]
    test = [d for d in data if d[0]["ts"] >= calibration_end]
    return train, calibration, test


def selective_stack(train, calibration, test, target_coverage=0.4):
    """Fit on train, calibrate/select using calibration only, and evaluate once on the later test slice."""
    train = [d for d in train if d[2] in ("UP", "DOWN")]
    calibration = [d for d in calibration if d[2] in ("UP", "DOWN")]
    test = [d for d in test if d[2] in ("UP", "DOWN")]
    if (len(train) < 200 or len(calibration) < 50 or len(test) < 1
            or len({d[2] for d in train}) < 2 or len({d[2] for d in calibration}) < 2):
        return {"status": "INSUFFICIENT CHRONOLOGICAL DATA",
                "train_n": len(train), "calibration_n": len(calibration), "test_n": len(test)}

    def disagreement(d):
        value = d[4].get("disagreement")
        return value if d[4].get("n", 0) >= 2 and isinstance(value, (int, float)) else None

    disagreement_values = [value for d in calibration if (value := disagreement(d)) is not None]
    disagreement_limit = percentile(disagreement_values, 0.75)
    if disagreement_limit is None:
        return {"status": "INSUFFICIENT MULTI-ENGINE CALIBRATION",
                "train_n": len(train), "calibration_n": len(calibration), "test_n": len(test)}

    best_single = None
    best_metric = None
    for engine in ENGINES:
        items = [(abs(d[3][engine] - 0.5), "UP" if d[3][engine] > 0.5 else "DOWN", d[2], d[0]["ticker"])
                 for d in calibration if d[3].get(engine) is not None]
        metric = acc_at_coverage(items, cov=target_coverage)
        if metric is not None and (best_metric is None or metric["accuracy"] > best_metric["accuracy"]):
            best_single, best_metric = engine, metric

    def evaluate_variant(omitted):
        def features(d):
            return vec({e: None if e in omitted else d[3].get(e) for e in ENGINES})

        model = fit_stack([features(d) for d in train], [float(d[2] == "UP") for d in train])
        raw_cal = [model(features(d)) for d in calibration]
        calibrate = fit_platt(raw_cal, [float(d[2] == "UP") for d in calibration])
        cal_probs = [calibrate(p) for p in raw_cal]
        confidence_cal = [abs(p - 0.5) for p, d in zip(cal_probs, calibration)
                          if disagreement(d) is not None and disagreement(d) <= disagreement_limit]
        confidence_limit = percentile(confidence_cal, 1 - target_coverage)
        if confidence_limit is None:
            return {"status": "NO CALIBRATION SELECTIONS"}
        selected = []
        for d in test:
            p = calibrate(model(features(d)))
            if (disagreement(d) is not None and disagreement(d) <= disagreement_limit
                    and abs(p - 0.5) >= confidence_limit):
                selected.append((d, p))
        pairs = defaultdict(list)
        for d, p in selected:
            baseline = d[3].get(best_single) if best_single else None
            if baseline is not None:
                pairs[d[0]["ticker"]].append((("UP" if p > 0.5 else "DOWN") == d[2],
                                              ("UP" if baseline > 0.5 else "DOWN") == d[2]))
        correct = sum(("UP" if p > 0.5 else "DOWN") == d[2] for d, p in selected)
        brier = sum((p - float(d[2] == "UP")) ** 2 for d, p in selected)
        return {
            "status": "EVALUATED",
            "selected_n": len(selected),
            "selected_markets": len({d[0]["ticker"] for d, _ in selected}),
            "coverage": round(len(selected) / len(test), 3),
            "selective_accuracy": round(correct / len(selected), 3) if selected else None,
            "selective_brier": round(brier / len(selected), 4) if selected else None,
            "calibration_confidence_limit": round(confidence_limit, 4),
            "paired_test_n": sum(len(v) for v in pairs.values()),
            "paired_test_markets": len(pairs),
            "ensemble_minus_single_accuracy_ci95_same_calls": {
                "single": best_single, "ci": boot_diff(pairs)
            } if best_single else None,
        }

    variants = {"all_engines": evaluate_variant(())}
    for engine in ENGINES:
        variants[f"without_{engine}"] = evaluate_variant((engine,))
    full = variants["all_engines"]
    if full["status"] != "EVALUATED":
        return {"status": full["status"], "train_n": len(train),
                "calibration_n": len(calibration), "test_n": len(test)}
    return {
        "status": "EVALUATED",
        "train_n": len(train), "calibration_n": len(calibration), "test_n": len(test),
        "test_markets": len({d[0]["ticker"] for d in test}),
        "calibration_disagreement_limit": round(disagreement_limit, 4),
        "strongest_single_selected_on_calibration": best_single,
        "single_calibration_accuracy_top_target_coverage": best_metric["accuracy"] if best_metric else None,
        **full,
        "ablation": variants,
    }


def vec(sc):
    return [0.0 if sc.get(e) is None else logit(sc[e]) for e in ENGINES] + [1.0 if sc.get(e) is None else 0.0 for e in ENGINES]


def boot_diff(pairs, B=2000, seed=5):
    """pairs: {ticker: [(ok_a, ok_b), ...]} on the same calls -> CI of accuracy(a) - accuracy(b)."""
    keys = list(pairs)
    if not keys:
        return None
    rnd, vals = random.Random(seed), []
    for _ in range(B):
        s = n = 0
        for _k in keys:
            for a, b in pairs[keys[rnd.randrange(len(keys))]]:
                s += a - b
                n += 1
        vals.append(s / n if n else 0)
    vals.sort()
    return [round(vals[int(.025 * B)], 4), round(vals[int(.975 * B) - 1], 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows, by = load(a.master)
    rep = {"study": "master decision layer prospective ablation (research)", "rows": len(rows),
           "markets": len(by), "horizons": {}}
    timestamps = sorted({r["ts"] for r in rows})
    cut = timestamps[len(timestamps) // 2] if timestamps else 0
    for h in HS:
        data = []
        for r in rows:
            if r["secs_left"] < h + 5:
                continue
            for side in ("UP", "DOWN"):
                lab = label(by, r, side, h)
                if lab is None:
                    continue
                s = r["sides"][side]
                data.append((r, side, lab, s["scores"], s["agreement"]))
        res = {"n": len(data), "flat_share": round(sum(d[2] == "FLAT" for d in data) / len(data), 3) if data else None}
        train, calibration, adaptive_test = chronological_slices(data, h)
        later = [d for d in data if d[0]["ts"] >= cut]
        train_for_holdout = [d for d in data if d[0]["ts"] + h + 5 < cut]
        for e in ENGINES:
            res[e] = acc_at_coverage([(abs(d[3][e] - .5), "UP" if d[3][e] > .5 else "DOWN", d[2], d[0]["ticker"])
                                      for d in later if d[3].get(e) is not None])
        res["mean_logit"] = acc_at_coverage([(abs(d[4].get("mean_logit", 0)), "UP" if d[4].get("mean_logit", 0) > 0
                                              else "DOWN", d[2], d[0]["ticker"]) for d in later if d[4].get("n")])
        for name, cond in (("unanimous2", lambda g: g.get("unanimous")),
                           ("unanimous3", lambda g: g.get("unanimous") and g.get("n", 0) >= 3)):
            res[name] = acc_at_coverage([(abs(d[4]["mean_logit"]), "UP" if d[4]["up_votes"] else "DOWN", d[2],
                                          d[0]["ticker"]) for d in later if d[4].get("n") and cond(d[4])], cov=1.0)
        res["calibrated_selective"] = selective_stack(train, calibration, adaptive_test)
        tr = [d for d in train_for_holdout if d[2] in ("UP", "DOWN")]
        if len(tr) >= 200 and 0 < sum(d[2] == "UP" for d in tr) < len(tr):
            st = fit_stack([vec(d[3]) for d in tr], [1.0 if d[2] == "UP" else 0.0 for d in tr])
            items = [(abs(st(vec(d[3])) - .5), "UP" if st(vec(d[3])) > .5 else "DOWN", d[2], d[0]["ticker"])
                     for d in later]
            res["stack"] = acc_at_coverage(items)
            lv = [d for d in later if d[2] in ("UP", "DOWN")]
            res["stack_brier"] = round(sum((st(vec(d[3])) - (d[2] == "UP")) ** 2 for d in lv) / len(lv), 4) if lv else None
            best = max((e for e in ENGINES if res.get(e)), key=lambda e: res[e]["accuracy"], default=None)
            if best:
                pairs = defaultdict(list)
                for d in later:
                    if d[2] not in ("UP", "DOWN") or d[3].get(best) is None:
                        continue
                    ps = st(vec(d[3]))
                    pairs[d[0]["ticker"]].append((("UP" if ps > .5 else "DOWN") == d[2],
                                                  ("UP" if d[3][best] > .5 else "DOWN") == d[2]))
                res["stack_minus_best_single_all_calls_ci95"] = {"best": best, "ci": boot_diff(pairs)}
        rep["horizons"][str(h)] = res
    with open(a.out, "w") as fh:
        json.dump(rep, fh, indent=1)
    print(json.dumps(rep, indent=1)[:4000])


if __name__ == "__main__":
    main()
