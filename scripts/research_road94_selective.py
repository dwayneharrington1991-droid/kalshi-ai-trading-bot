"""Offline selection and staged forecast fitting for high-upside opportunities."""
from __future__ import annotations

from dataclasses import dataclass
from collections import Counter

import numpy as np

CUTS = (.50, .65, .80, .90, .94, .97, .99)
FAMILIES = ("quote_direct", "book_direct", "book_staged")
MIN_MARKETS = 100
MIN_DAYS = 5
GOAL = .94
MANUAL = (3, 5, 10, 15)
PRIMARY = 5


@dataclass(frozen=True)
class Row:
    market: str
    opened: float
    t: int
    side: str
    features: tuple[float, ...]
    target: float
    labels: tuple[int | None, ...]
    adverse: int | None
    eta: float | None
    net: float | None
    lead: float | None

    @property
    def usable(self):
        if 0 in self.labels:
            return 0
        if None in self.labels:
            return None
        return 1


def coefficients(x, y):
    from sklearn.linear_model import LogisticRegression

    if len(y) < 50 or min(np.sum(y == 1), np.sum(y == 0)) < 5:
        return None
    center, width = x.mean(axis=0), x.std(axis=0)
    width = np.where(width > 1e-8, width, 1.)
    estimator = LogisticRegression(C=.3, max_iter=400).fit((x - center) / width, y)
    return {"center": center.tolist(), "scale": width.tolist(), "coef": estimator.coef_[0].tolist(),
            "intercept": float(estimator.intercept_[0])}


def matrix(rows, family):
    n = 8 if family == "quote_direct" else len(rows[0].features)
    return np.array([(*row.features[:n], row.target) for row in rows])


def fit(rows, family):
    x = matrix(rows, family)
    models = []
    if family != "book_staged":
        indices = [j for j, row in enumerate(rows) if row.usable is not None]
        models.append(coefficients(x[indices], np.array([rows[j].usable for j in indices])))
    else:
        for i in range(len(rows[0].labels)):
            indices = [j for j, r in enumerate(rows) if r.labels[i] is not None and all(r.labels[:i])]
            models.append(coefficients(x[indices], np.array([rows[j].labels[i] for j in indices])))
    return models if all(model is not None for model in models) else None


def predict(rows, family, specs):
    from scipy.special import expit

    x = matrix(rows, family)
    return np.prod([expit(((x - s["center"]) / s["scale"]) @ s["coef"] + s["intercept"]) for s in specs], axis=0)


def lower_bound(wins, n, alpha=.05):
    from scipy.stats import beta

    return float(beta.ppf(alpha, wins, n - wins + 1)) if wins else 0.


def first_warnings(rows, scores, threshold):
    chosen = {}
    for row, score in sorted(zip(rows, scores, strict=True), key=lambda v: (v[0].opened, v[0].t, v[0].side)):
        if score >= threshold:
            chosen.setdefault(row.market, row)
    return list(chosen.values())


def metrics(rows, warnings, alpha=.05):
    wins = sum(r.usable == 1 for r in warnings)
    market_count = len({r.market for r in rows})
    reachable = len({r.market for r in rows if r.usable == 1})
    count = len(warnings)
    miss = sum(r.usable is None for r in warnings)
    complete = [r for r in warnings if r.net is not None]
    return {
        "eligible_markets": market_count, "reachable_markets": reachable, "warning_markets": count,
        "actionable_hits": wins, "unresolved_warnings": miss, "wrong_or_late_warnings": count - wins - miss,
        "precision_conservative": wins / count if count else None,
        "precision_upper_if_all_missing_hit": (wins + miss) / count if count else None,
        "one_sided_lower_diagnostic": lower_bound(wins, count, alpha) if count else None,
        "coverage": count / market_count if market_count else None, "recall": wins / reachable if reachable else None,
        "warning_utc_days": len({int(r.opened) // 86400 for r in warnings}),
        "usable_lead_median_s": median(r.lead for r in warnings if r.usable == 1),
        "time_to_target_median_s": median(r.eta for r in warnings if r.usable == 1),
        "priced_warnings": len(complete),
        "mean_simulated_net_dollars_priced": float(np.mean([r.net for r in complete])) if complete else None,
        "stage_labels_on_warnings": [dict(Counter(str(r.labels[i]) for r in warnings)) for i in range(len(rows[0].labels))],
    }


def median(values):
    data = list(values)
    return float(np.median(data)) if data else None


def threshold_curve(rows, scores, comparisons=len(FAMILIES)):
    return [(cut, metrics(rows, first_warnings(rows, scores, cut), .05 / (comparisons * len(CUTS)))) for cut in CUTS]


def qualified(curve):
    for cut, m in curve:
        if (m["warning_markets"] >= MIN_MARKETS and m["warning_utc_days"] >= MIN_DAYS
                and m["one_sided_lower_diagnostic"] >= GOAL):
            return cut
    return None




def fit_diagnostics(rows, family):
    """Separate conditional timing and downside forecasts for ablation."""
    from sklearn.linear_model import Ridge

    x = matrix(rows, family)
    timings = [i for i, row in enumerate(rows) if row.eta is not None]
    adverse = [i for i, row in enumerate(rows) if row.adverse is not None]
    result = {}
    if len(timings) >= 30:
        times = np.array([rows[i].eta for i in timings])
        model = Ridge(alpha=10).fit(x[timings], np.log(times))
        result["timing"] = {"coef": model.coef_.tolist(), "intercept": float(model.intercept_),
                            "baseline_seconds": float(np.median(times))}
    if adverse:
        result["downside"] = coefficients(x[adverse], np.array([rows[i].adverse for i in adverse]))
    return result


def score_diagnostics(rows, family, models):
    from scipy.special import expit

    x = matrix(rows, family)
    result = {}
    timing = models.get("timing")
    eligible = [i for i, row in enumerate(rows) if row.eta is not None]
    if timing and eligible:
        actual = np.array([rows[i].eta for i in eligible])
        estimate = np.exp(x[eligible] @ timing["coef"] + timing["intercept"])
        result["conditional_time_mae_s"] = float(np.mean(np.abs(actual - estimate)))
        result["conditional_time_fit_median_mae_s"] = float(np.mean(np.abs(actual - timing["baseline_seconds"])))
        result["time_matched_rows"] = len(eligible)
    adverse = models.get("downside")
    eligible = [i for i, row in enumerate(rows) if row.adverse is not None]
    if adverse and eligible:
        truth = np.array([rows[i].adverse for i in eligible])
        estimate = expit(((x[eligible] - adverse["center"]) / adverse["scale"]) @ adverse["coef"] + adverse["intercept"])
        result["downside_brier_resolved"] = float(np.mean((estimate - truth)**2))
        result["downside_matched_rows"] = len(eligible)
    return result


def calibrator(rows, scores):
    from sklearn.isotonic import IsotonicRegression

    indices = [i for i, row in enumerate(rows) if row.usable is not None]
    labels = np.array([rows[i].usable for i in indices])
    if len(indices) < 100 or min(np.sum(labels == 0), np.sum(labels == 1)) < 20:
        return None
    count = Counter(rows[i].market for i in indices)
    weights = np.array([1 / count[rows[i].market] for i in indices])
    model = IsotonicRegression(out_of_bounds="clip").fit(scores[indices], labels, sample_weight=weights)
    return {"raw": model.X_thresholds_.tolist(), "calibrated": model.y_thresholds_.tolist()}


def apply_calibration(scores, model):
    return np.interp(scores, model["raw"], model["calibrated"]) if model is not None else scores


def brier_diagnostics(rows, scores):
    known = np.array([row.usable is not None for row in rows])
    conservative = np.array([row.usable == 1 for row in rows])
    errors = (scores - conservative)**2
    return {"matched_resolved_rows": int(known.sum()),
            "resolved_brier": float(errors[known].mean()) if known.any() else None,
            "brier_missing_treated_as_misses": float(errors.mean())}
