"""Development-only first-passage quote proxy for sizeable contract appreciation."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road94_price_path import ARCHIVE, BOUNDS, DURATION, features, group_feed, quote_grid
from research_sledgehammer_cohort import Registry

# July 6–7 sets targets. July 8–12 fits risks. July 13–15 is a development check.
TARGET_END = 1783468800
HORIZONS = (30, 60, 120)
DELAYS = (3, 5, 10, 15)
CHECK_DELAY = 5
CUTS = (.50, .80, .94)
MIN_MOVE = .20
MAX_ASK = .70
STOP = .05
TARGET_QUANTILE = .90
CLOCK_STEP = 5
EVENTS = ("waiting", "target", "downside", "unobserved")


def load_development(path):
    import pyarrow.parquet as pq

    guard_cohort(Registry(ARCHIVE, {"july_development_only": (BOUNDS[0], BOUNDS[2])}, 0))
    with ZipFile(BytesIO(_pinned(path, ARCHIVE, 10_000_000))) as archive:
        for name in ("top", "trades"):
            item = archive.getinfo(f"btc_15m__{name}.parquet")
            if item.file_size > 6_000_000:
                raise ValueError("archive member too large")
            table = pq.read_table(BytesIO(archive.read(item)),
                                  filters=[("window_start", ">=", BOUNDS[0]), ("window_start", "<", BOUNDS[2])])
            if table.num_rows > 2_000_000:
                raise ValueError("archive row limit")
            yield group_feed(table.to_pydict(), flow=name == "trades")


def collect(top, trades):
    result = {h: [] for h in HORIZONS}
    for market_side, raw in sorted(top.items()):
        opening, side = market_side
        if not BOUNDS[0] <= opening < BOUNDS[2]:
            raise ValueError("outside development; prior assessment is excluded")
        grid = quote_grid(raw)
        for t, x in features(grid, trades.get(market_side, ())):
            for h in HORIZONS:
                if t + h < DURATION:
                    result[h].append((opening, side, t, x, grid[t:t + h + 1]))
    return result


def observed_first(path, target, delay):
    """Track competing events and censor at the first unavailable sampled quote."""
    arrival = 2 + delay
    if not np.isfinite(path[:arrival + 1]).all():
        return "unobserved", arrival
    paid = path[arrival, 1]
    if paid > path[0, 1] + 1e-9:
        return "entry_repriced", arrival
    for t, bid in enumerate(path[arrival + 1:, 0], start=arrival + 1):
        if not np.isfinite(bid):
            return "unobserved", t
        if bid <= paid - STOP + 1e-9:
            return "downside", t
        if bid >= target:
            for after in range(t + 1, min(t + delay + 1, len(path))):
                delayed_bid = path[after, 0]
                if not np.isfinite(delayed_bid):
                    return "unobserved", after
                if delayed_bid <= paid - STOP + 1e-9:
                    return "downside", after
            if t + delay >= len(path):
                return "unobserved", len(path) - 1
            if path[t + delay, 0] >= target:
                return "target", t + delay
            return "repriced_exit", t + delay
    return "waiting", len(path) - 1


def expand_risks(matrix, events, bins):
    """For each path expose only bins up to and including its first event."""
    x, y = [], []
    for row, (reason, second) in zip(matrix, events, strict=True):
        if reason == "entry_repriced":
            reason = "downside"
        if reason == "repriced_exit":
            reason = "downside"
        event_bin = min(bins - 1, (second - 1) // CLOCK_STEP)
        for step in range(event_bin + 1):
            x.append((*row, step / bins))
            y.append(EVENTS.index(reason) if step == event_bin else 0)
    return np.asarray(x), np.asarray(y)


def incidence(hazard, classes):
    """Convert cause-specific hazards to cumulative probabilities for first events."""
    hazard = np.asarray(hazard)
    if (hazard.ndim != 3 or hazard.shape[-1] != len(classes) or len(set(classes)) != len(classes)
            or any(c not in range(len(EVENTS)) for c in classes) or 0 not in classes
            or not np.isfinite(hazard).all() or (hazard < 0).any()
            or not np.allclose(hazard.sum(axis=-1), 1)):
        raise ValueError("invalid competing-risk probabilities")
    survival = hazard[:, :, classes.index(0)]
    before = np.concatenate((np.ones((len(survival), 1)), np.cumprod(survival[:, :-1], axis=1)), axis=1)
    values = {"no_event": np.prod(survival, axis=1)}
    for code, cause in enumerate(EVENTS[1:], 1):
        values[cause] = ((hazard[:, :, classes.index(code)] * before).sum(axis=1)
                         if code in classes else np.zeros(len(survival)))
    return values


def high_upside(ask, target):
    return 0 < ask <= MAX_ASK and target - ask >= max(MIN_MOVE, ask * .50) - 1e-9


def qualify(rows, scores, cut):
    chosen = {}
    for i, (row, _) in enumerate(rows):
        opening, side, t, _, _ = row
        if scores[i] < cut:
            continue
        previous = chosen.get(opening)
        if previous is None or (t, side) < previous[:2]:
            chosen[opening] = (t, side, i)
    return [entry[-1] for entry in chosen.values()]


def replay_summary(rows, scores, cut, eligible_markets):
    indices = qualify(rows, scores, cut)
    result = {"selected_markets": len(indices), "coverage": len(indices) / eligible_markets, "delays": {}}
    for delay in DELAYS:
        all_events = [observed_first(row[4], target, delay) for row, target in rows]
        outcomes = Counter(all_events[i][0] for i in indices)
        target_markets = len({row[0] for (row, _), outcome in zip(rows, all_events, strict=True)
                              if outcome[0] == "target"})
        result["delays"][delay] = {
            "counts": dict(outcomes), "target_precision_all_warnings": outcomes["target"] / len(indices) if indices else None,
            "target_opportunity_markets": target_markets,
            "market_recall": outcomes["target"] / target_markets if target_markets else None,
        }
    return result


def evaluate(rows, horizon):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    fit = [r for r in rows if r[0] < TARGET_END and np.isfinite(r[4][:, 0]).all()]
    risk = [r for r in rows if TARGET_END <= r[0] < BOUNDS[1]]
    check = [r for r in rows if BOUNDS[1] <= r[0] < BOUNDS[2]]
    support = {"target_fit_complete_markets": len({r[0] for r in fit}),
               "risk_fit_markets": len({r[0] for r in risk}), "development_check_markets": len({r[0] for r in check}),
               "development_check_rows": len(check)}
    if not risk or not check:
        return {**support, "status": "MISSING_DEVELOPMENT_PHASE"}
    if support["target_fit_complete_markets"] < 12 or len(fit) < 80:
        return {**support, "status": "INSUFFICIENT_COMPLETE_TARGET_FIT"}
    model = HistGradientBoostingRegressor(loss="quantile", quantile=TARGET_QUANTILE, max_iter=35, max_leaf_nodes=5,
                                           min_samples_leaf=25, l2_regularization=1, early_stopping=False, random_state=90260)
    model.fit(np.array([p[3] for p in fit]), np.array([p[4][1:, 0].max() - p[3][0] for p in fit]))

    def cases(selection):
        x = np.asarray([r[3] for r in selection])
        target = np.clip(x[:, 0] + model.predict(x), 0., 1.)
        return [(row, at) for row, at in zip(selection, target, strict=True) if high_upside(row[3][1], at)]

    train, test = cases(risk), cases(check)
    support.update({"risk_fit_high_upside_rows": len(train), "check_high_upside_rows": len(test),
                    "check_high_upside_markets": len({r[0] for r, _ in test})})
    eligible_markets = support["development_check_markets"]
    if not train or not test:
        return {**support, "status": "NO_HIGH_UPSIDE_SUPPORT"}
    labels = [observed_first(r[4], target, CHECK_DELAY) for r, target in train]
    evaluation = [observed_first(r[4], target, CHECK_DELAY) for r, target in test]
    truth = np.array([label == "target" for label, _ in evaluation])
    unresolved = np.array([label == "unobserved" for label, _ in evaluation])
    result = {**support, "fit_outcomes": dict(Counter(event for event, _ in labels)),
              "check_outcomes": dict(Counter(event for event, _ in evaluation)), "families": {}}
    # Width and level forecasts remain independent of the barrier outcome model.
    result["check_target_summary"] = {
        "entry_price_fraction_median": float(np.median([r[3][1] for r, _ in test])),
        "upper_price_fraction_median": float(np.median([t for _, t in test])),
    }
    for family, features_n in (("price_band", 4), ("quote", 8), ("quote_with_reported_flow", 14)):
        def matrix(items):
            return np.asarray([(*row[3][:features_n], target - row[3][1]) for row, target in items])

        bins = horizon // CLOCK_STEP
        x, y = expand_risks(matrix(train), labels, bins)
        if 1 not in y or 0 not in y:
            continue
        clf = make_pipeline(StandardScaler(), LogisticRegression(C=.2, max_iter=300))
        clf.fit(x, y)
        xt = matrix(test)
        tensor = np.column_stack((np.repeat(xt, bins, axis=0), np.tile(np.arange(bins) / bins, len(xt))))
        probs = clf.predict_proba(tensor).reshape(len(xt), bins, -1)
        risks = incidence(probs, list(clf[-1].classes_))
        target_scores = risks["target"]
        result["families"][family] = {
            "mean_target": float(target_scores.mean()), "mean_downside_or_reprice": float(risks["downside"].mean()),
            "mean_unobserved": float(risks["unobserved"].mean()),
            "brier_target_all_attempts": float(np.mean((target_scores - truth)**2)),
            "brier_resolved_target": float(np.mean((target_scores[~unresolved] - truth[~unresolved])**2))
                                     if (~unresolved).any() else None,
            "warning_cuts": {cut: replay_summary(test, target_scores, cut, eligible_markets) for cut in CUTS},
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    rows = collect(*load_development(args.archive))
    payload = {"scope": "development_only_polymarket_quote_proxy_no_fills",
               "archive_sha256": ARCHIVE, "splits": [BOUNDS[0], TARGET_END, BOUNDS[1], BOUNDS[2]],
               "results": {h: evaluate(rows[h], h) for h in HORIZONS}}
    raw = _json_bytes(payload)
    _new_file(args.out, raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
