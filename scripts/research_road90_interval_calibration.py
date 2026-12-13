"""Post-fit market-level interval calibration for a separate registered price study.

This adjusts uncertainty bands only. It never changes the existing target point
forecast, decision threshold, or executable-trade rules.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

ALPHA = .10
MIN_MARKETS = 20
TARGETS = {"executable_peak_bid", "terminal_executable_bid", "minimum_executable_bid"}
HORIZONS = {5, 10, 15, 20, 30, 45, 60, 120, 180, 210, 240, 270, 300}


def _number(x):
    return type(x) in (float, int) and abs(x) <= 1e12 and math.isfinite(x)


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(x in "0123456789abcdef" for x in value)


@dataclass(frozen=True)
class Row:
    market: str
    opening: float
    side: str
    decision: float
    regime: str
    regime_received: float
    lo: float
    hi: float
    outcome: float | None
    known_at: float | None


@dataclass(frozen=True)
class Scope:
    model_sha256: str
    horizon_s: int
    target: str

    def validate(self):
        if not _digest(self.model_sha256) or self.target not in TARGETS or self.horizon_s not in HORIZONS:
            raise ValueError("invalid interval research scope")


@dataclass(frozen=True)
class Frozen:
    scope: Scope
    correction: float
    regime_corrections: tuple
    calibrated_markets: frozenset
    ready_at: float
    resolved_markets: int


def _rows(rows, scope):
    scope.validate()
    rows = tuple(rows)
    seen, openings, ticker_at = set(), {}, {}
    for row in rows:
        if (not isinstance(row.market, str) or not row.market or row.side not in ("UP", "DOWN")
                or not isinstance(row.regime, str) or not row.regime or len(row.regime) > 80
                or not all(_number(v) for v in (row.opening, row.decision, row.regime_received, row.lo, row.hi))
                or not row.opening <= row.decision < row.opening + 900
                or row.decision + scope.horizon_s >= row.opening + 900
                or not row.decision - 5 <= row.regime_received <= row.decision
                or not 0 <= row.lo <= row.hi <= 1):
            raise ValueError("invalid forecast identity, evidence clock or interval")
        if row.outcome is None:
            if row.known_at is not None:
                raise ValueError("missing outcome cannot carry a known clock")
        elif (not _number(row.outcome) or not 0 < row.outcome < 1 or not _number(row.known_at)
              or not row.decision + scope.horizon_s <= row.known_at <= row.opening + 900):
            raise ValueError("outcome is unexecutable or matured at the wrong clock")
        key = row.market, row.side, row.decision
        if (key in seen or openings.setdefault(row.market, row.opening) != row.opening
                or ticker_at.setdefault(row.opening, row.market) != row.market):
            raise ValueError("duplicate or inconsistent decision")
        seen.add(key)
    timeline = sorted(ticker_at)
    if any(later < earlier + 900 for earlier, later in zip(timeline, timeline[1:])):
        raise ValueError("overlapping assessment market clocks")
    return rows


def _adjustment(worst_by_market):
    ordered = sorted(worst_by_market.values())
    if len(ordered) < MIN_MARKETS:
        return None
    rank = math.ceil((len(ordered) + 1) * (1 - ALPHA))
    return ordered[rank - 1] if rank <= len(ordered) else None


def calibrate(rows, scope):
    """Use max interval miss per market to account for repeated decisions."""
    rows = _rows(rows, scope)
    worst = {}
    by_regime = defaultdict(dict)
    for row in rows:
        if row.outcome is None:
            continue
        residual = max(0., row.lo - row.outcome, row.outcome - row.hi)
        worst[row.market] = max(residual, worst.get(row.market, 0.))
        group = by_regime[row.regime]
        group[row.market] = max(residual, group.get(row.market, 0.))
    correction = _adjustment(worst)
    if correction is None:
        raise ValueError("insufficient resolved calibration markets")
    regimes = tuple((regime, value) for regime, members in sorted(by_regime.items())
                    if (value := _adjustment(members)) is not None)
    return Frozen(scope, correction, regimes, frozenset(row.market for row in rows),
                  max(row.opening + 900 for row in rows), len(worst))


def interval(model, row):
    adjusted = dict(model.regime_corrections).get(row.regime, model.correction)
    return max(0., row.lo - adjusted), min(1., row.hi + adjusted)


def assess(model, rows):
    rows = _rows(rows, model.scope)
    if any(r.market in model.calibrated_markets or r.opening < model.ready_at for r in rows):
        raise ValueError("assessment overlaps or precedes the frozen calibration cohort")
    outcomes = defaultdict(list)
    for row in rows:
        outcomes["all"].append(row)
        outcomes["regime:" + row.regime].append(row)
    output = {}
    for name, group in outcomes.items():
        observed = [r for r in group if r.outcome is not None]
        bounds = [(r, *interval(model, r)) for r in observed]
        by_market = {}
        for row, lo, hi in bounds:
            by_market[row.market] = by_market.get(row.market, True) and lo <= row.outcome <= hi
        output[name] = {
            "decisions": len(group), "resolved": len(observed), "unresolved": len(group) - len(observed),
            "resolved_markets": len(by_market),
            "fraction_markets_all_resolved_inside": sum(by_market.values()) / len(by_market) if by_market else None,
            "raw_coverage_resolved": sum(r.lo <= r.outcome <= r.hi for r in observed) / len(observed) if observed else None,
            "adjusted_coverage_resolved": sum(lo <= r.outcome <= hi for r, lo, hi in bounds) / len(bounds) if bounds else None,
            "adjusted_mean_width": sum(hi - lo for _, lo, hi in bounds) / len(bounds) if bounds else None,
        }
    return output
