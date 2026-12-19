"""Development-only MASTER coordination and matched executable-net comparison."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
import hashlib
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_lower_price_scalps import DELAYS, economics
from research_master_v1 import EXCHANGE_QUOTE_CLOCK, LOCAL_QUOTE_CLOCK, MIN_MARKETS, parse_rows
from research_scalp import fee, num
from research_scalp_execution_audit import ARRIVAL_WINDOW
from research_sledgehammer_cohort import pinned_json, registry, span, utc_now
from research_xex import cluster_ci


HEAD = "expected_net_120"
THRESHOLDS = (0., .01, .03)
BANDS = ("20-29", "30-35", "36-45", "46-55", "56-65")
PROTECTED = {
    "sledgehammer-cohort-20261208-r3.json": "63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb",
    "master-v1-executable-20261214-proposal-a078c34.json": "8ec8e06adfd3f0e2f29e8deb3a76cee7891fed91007b15f8fc9b5838abe448cb",
    "joint-temporal-20261218-proposal.json": "7c7daeb042924f4083a50c4417492698bd32026e1d0564a7abe829349c52f456",
    "liquidity-tail-20261222-proposal.json": "8363783ffe4ac5adcf9d5a6512c2c9da001e7f88b0de515ea37b519666c528d5",
}


def protocol_sha256():
    files = closure((Path(__file__).stem, "research_master_executable_labels"))
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def guard_cohort(plan):
    folder = Path(__file__).resolve().parents[1] / "research_artifacts" / "cohorts"
    excluded = []
    for name, digest in PROTECTED.items():
        frozen = pinned_json(folder / name, digest)
        excluded.extend(span(bounds) for bounds in (*frozen["protected_windows"].values(), *frozen["windows"].values()))
    bidshadow = pinned_json(folder.parent / "bidshadow2/bidshadow2-study-20261212.json",
                            "f758b867d191534f973801134a344cb6af050b7630a298d5a19fc32944aba07e")
    excluded.extend(span(bounds) for bounds in (*bidshadow["protected_windows"].values(),
                                                (bidshadow["start"], bidshadow["end"])))
    for start, end in plan.spans.values():
        if any(start < hi and lo < end for lo, hi in excluded):
            raise ValueError("coordination study overlaps a reserved cohort")


@dataclass
class Dataset:
    markets: np.ndarray
    opens: np.ndarray
    known: np.ndarray
    quotes: np.ndarray
    engines: np.ndarray
    net: np.ndarray


def dataset(packet, plan, phase, versions, clock, delay):
    if phase not in ("fit", "calibration"):
        raise ValueError("coordination has no prospective scoring path")
    raw = packet["rows"]
    packet = {**packet, "rows": sorted(raw, key=lambda r: (r["opens_at"], r["decision_at"], r["side"]))}
    parsed, coverage = parse_rows(packet, plan, phase, HEAD, versions, quote_clock=clock)
    if not parsed:
        raise ValueError("no complete, timestamped engine and quote observations")
    opening = {row["ticker"]: row["opens_at"] for row in raw}
    maturity = defaultdict(float)
    for row in raw:
        label = row.get("label")
        if label is not None:
            deadline = num(label.get("known_at"))
            if deadline != row["decision_at"] + 120 + delay + ARRIVAL_WINDOW:
                raise ValueError("executable label does not match the registered reaction delay")
            ticker = row["ticker"]
            maturity[ticker] = max(maturity[ticker], deadline)
    tickers = [row[0] for row in parsed]
    return Dataset(np.asarray(tickers), np.asarray([opening[t] for t in tickers]),
                   np.asarray([maturity[t] for t in tickers]), np.asarray([row[1:3] for row in parsed]),
                   np.asarray([row[3] for row in parsed]), np.asarray([row[4] for row in parsed], dtype=float)), coverage


def ridge(train, target, test):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    return make_pipeline(StandardScaler(), Ridge(alpha=1.)).fit(train, target).predict(test)


def matrices(data):
    spread = data.quotes[:, 1] - data.quotes[:, 0]
    return np.column_stack((data.quotes.mean(axis=1), spread)), spread


def base_forecasts(fit, assessment, train, assess):
    quotes, _ = matrices(fit)
    quotes_enrolled, _ = matrices(assessment)
    arrays = [(quotes, quotes_enrolled)]
    for i in range(fit.engines.shape[1]):
        arrays.append((np.column_stack((quotes, fit.engines[:, i])),
                       np.column_stack((quotes_enrolled, assessment.engines[:, i]))))
    return np.column_stack([ridge(x[train], fit.net[train], z[assess]) for x, z in arrays])


def chronological_oof(fit):
    """Whole market folds. Any market with an immature outcome is purged in full."""
    usable = np.isfinite(fit.net)
    blocks = np.array_split(np.unique(fit.opens[usable]), 4)
    inputs = np.full((len(fit.net), fit.engines.shape[1] + 1), np.nan)
    fold_counts = []
    for block in blocks[1:]:
        if not len(block):
            continue
        start = block[0]
        train = usable & (fit.opens + 900 <= start) & (fit.known < start)
        assess = usable & np.isin(fit.opens, block)
        n_train = len(set(fit.markets[train]))
        if n_train < MIN_MARKETS:
            continue
        inputs[assess] = base_forecasts(fit, fit, train, assess)
        fold_counts.append({"train_markets": n_train, "held_out_markets": len(set(fit.markets[assess]))})
    return inputs, fold_counts


def loss_report(data, forecasts, baseline):
    known = np.isfinite(data.net)
    error = abs(forecasts[known] - data.net[known])
    delta = error - abs(baseline[known] - data.net[known])
    paired = defaultdict(lambda: [0., 0])
    for key, difference in zip(data.markets[known], delta):
        paired[key][0] += float(difference)
        paired[key][1] += 1
    return {"known_rows": int(known.sum()), "mae": float(error.mean()), "paired_mae_delta95": cluster_ci(paired),
            "mean_prediction_on_known": float(forecasts[known].mean()),
            "mean_net_on_known": float(data.net[known].mean())}


def entry_bands(asks):
    # Half-open intervals include fractional-cent quotes without rounding.
    return np.asarray(BANDS)[np.searchsorted((.30, .36, .46, .56), asks, side="right")]


def selection(data, forecasts, baseline):
    bands = entry_bands(data.quotes[:, 1])
    rows = []
    for ticker, ask, outcome in zip(data.markets, data.quotes[:, 1], data.net):
        known = np.isfinite(outcome)
        # Worst-case premium plus both fee legs at the registered maximum multiplier.
        lower = float(outcome) if known else -float(ask) - 2 * fee(.50, 1, 10.)
        upper = float(outcome) if known else 1. - float(ask)
        rows.append({"ticker": str(ticker), "net": float(outcome) if known else None, "lower": lower, "upper": upper,
                     "entry": "verified_net" if known else "net_unresolved", "hit": None, "time_hit": None})
    masks = {"all": np.ones(len(rows), dtype=bool), **{k: bands == k for k in BANDS}}
    result = {}
    for limit in THRESHOLDS:
        chosen = forecasts > limit
        control = baseline > limit
        report = {}
        for name, cohort in masks.items():
            stats = economics([row for row, use in zip(rows, cohort & chosen) if use], int(cohort.sum()))
            paired = defaultdict(lambda: [0., 0])
            for row, selected, reference, eligible in zip(rows, chosen, control, cohort):
                if eligible:
                    cluster = paired[row["ticker"]]
                    if selected and not reference:
                        cluster[0] += row["lower"]
                    if reference and not selected:
                        cluster[0] -= row["upper"]
                    cluster[1] += 1
            stats["conservative_net_delta_per_eligible"] = (
                sum(cluster[0] for cluster in paired.values()) / int(cohort.sum()) if paired else None
            )
            stats["conservative_net_delta_per_eligible_ci95"] = cluster_ci(paired)
            report[name] = stats
        result[str(limit)] = report
    return result


def engine_agreement(data, independent):
    """Descriptive diagnostics on the same observed decisions, grouped inference stays in the policy report."""
    known = np.isfinite(data.net)
    result = {}
    for left, right in combinations(independent, 2):
        a, b = independent[left][known], independent[right][known]
        errors = a - data.net[known], b - data.net[known]
        correlation = None
        if all(np.ptp(error) > 0 for error in errors):
            correlation = float(np.corrcoef(*errors)[0, 1])
        result[f"{left}:{right}"] = {"rows": len(a), "markets": len(set(data.markets[known])),
                                      "residual_correlation": correlation,
                                      "opposite_qualification_fraction": float(np.mean((a > 0) != (b > 0)))}
    return result


def compare(fit, assessment, versions):
    known, assessed = np.isfinite(fit.net), np.isfinite(assessment.net)
    overlap = set(fit.markets) & set(assessment.markets)
    if (overlap or not len(assessment.opens) or max(fit.opens) + 900 > min(assessment.opens)
            or min(len(set(fit.markets[known])), len(set(assessment.markets[assessed]))) < MIN_MARKETS):
        raise ValueError("disjoint chronological fit and calibration with adequate observed markets are required")
    before = known & (fit.known < min(assessment.opens))
    oof, folds = chronological_oof(fit)
    oof_rows = before & np.isfinite(oof).all(axis=1)
    if min(len(set(fit.markets[before])), len(set(fit.markets[oof_rows]))) < MIN_MARKETS:
        raise ValueError("not enough matured out-of-fold markets for coordination")
    all_assess = np.ones(len(assessment.net), dtype=bool)
    base = base_forecasts(fit, assessment, before, all_assess)
    predicted = {"price_only": base[:, 0], **{f"price_plus_{name}": base[:, i + 1]
                                            for i, name in enumerate(versions)}}
    fit_quotes, _ = matrices(fit)
    assessed_quotes, _ = matrices(assessment)
    for name, interaction in (("master_existing_stack", False), ("master_existing_interactions", True)):
        def fields(quotes, engines):
            if interaction:
                return np.column_stack((quotes, engines, engines * (quotes[:, :1] - .5)))
            return np.column_stack((quotes, engines))
        predicted[name] = ridge(fields(fit_quotes, fit.engines)[before], fit.net[before],
                                fields(assessed_quotes, assessment.engines))
    predicted["equal_weight"] = base.mean(axis=1)
    predicted["master_oof_stack"] = ridge(oof[oof_rows], fit.net[oof_rows], base)

    for i, name in enumerate(versions, start=1):
        predicted[f"without_{name}"] = ridge(np.delete(oof[oof_rows], i, axis=1), fit.net[oof_rows],
                                            np.delete(base, i, axis=1))

    # Contemporaneous spread is a liquidity proxy, independent of future volatility.
    _, train_spread = matrices(fit)
    _, cal_spread = matrices(assessment)
    regime = lambda scores, spread: np.column_stack((scores, spread > .03, scores * (spread[:, None] > .03)))
    predicted["master_oof_spread_interaction"] = ridge(regime(oof[oof_rows], train_spread[oof_rows]), fit.net[oof_rows],
                                                      regime(base, cal_spread))
    reports = {}
    for name, forecast in predicted.items():
        if not np.isfinite(forecast).all():
            raise ValueError("invalid coordination forecast")
        reports[name] = {"loss": loss_report(assessment, forecast, predicted["price_only"]),
                         "qualification": selection(assessment, forecast, predicted["price_only"])}
    return {"status": "MATCHED_DEVELOPMENT_ONLY", "common_calibration_rows": len(assessment.net),
            "fit_mature_markets": len(set(fit.markets[before])), "oof_folds": folds,
            "oof_markets": len(set(fit.markets[oof_rows])), "comparisons": reports,
            "engine_agreement": engine_agreement(assessment, {name: predicted[f"price_plus_{name}"]
                                                              for name in versions})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "fit", "calibration"):
        parser.add_argument(f"--{name}", type=Path, required=True)
        parser.add_argument(f"--{name}-sha256", required=True)
    args = parser.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(args.registry, plan.digest)["master_coordination"]
        versions, clock, delay = spec["versions"], spec["quote_clock"], spec["delay"]
        if (spec["protocol_sha256"] != protocol_sha256() or delay not in DELAYS
                or clock not in (LOCAL_QUOTE_CLOCK, EXCHANGE_QUOTE_CLOCK) or not versions
                or any(name not in "ABCDEFGHIJK" or len(name) != 1 or not isinstance(version, str) or not version
                       for name, version in versions.items())):
            raise ValueError("the exact coordination protocol and producer versions must be independently registered")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("coordination reads mature development only during its registered gap")
        (fit, fit_coverage), (assessment, coverage) = [
            dataset(pinned_json(getattr(args, phase), getattr(args, f"{phase}_sha256")), plan, phase,
                    versions, clock, delay) for phase in ("fit", "calibration")
        ]
        result = compare(fit, assessment, versions)
        print(json.dumps({**result, "fit_coverage": fit_coverage, "calibration_coverage": coverage,
                          "delay_seconds": delay}, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
