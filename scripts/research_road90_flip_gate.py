"""Independent qualification and scoring for pre-onset, usable FLIP warnings.

The gate uses the first probability-qualified decision per market. Repeated calls
remain in descriptive counts but cannot multiply the statistical sample.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math

from scipy.stats import beta

HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
REACTIONS = (3, 5, 10, 15)
MIN_ADVANCE_S = (10, 15, 20)
THRESHOLDS = (.65, .75, .85, .90, .95, .975)
MIN_UNIT_MARKETS = 30
BLOCK_S = 3600
REQUIRED_PRECISION = .90
ALPHA = .05


@dataclass(frozen=True)
class Scope:
    model_sha256: str
    horizon: int
    delivery_s: int
    reaction_s: int
    min_advance_s: int
    # Number of distinct model/price-band scopes preregistered for this family.
    # Horizons, lead requirements, and manual delays are already corrected below.
    model_band_scopes: int
    band_low: float = 0.
    band_high: float = 1.

    def validate(self):
        if (not isinstance(self.model_sha256, str) or len(self.model_sha256) != 64
                or any(ch not in "0123456789abcdef" for ch in self.model_sha256)
                or self.horizon not in HORIZONS or self.delivery_s not in (0, 2, 5)
                or self.reaction_s not in REACTIONS or self.min_advance_s not in MIN_ADVANCE_S
                or type(self.model_band_scopes) is not int or not 1 <= self.model_band_scopes <= 200
                or not all(_finite(x) for x in (self.band_low, self.band_high))
                or not 0 <= self.band_low < self.band_high <= 1):
            raise ValueError("unregistered warning scope")

    @property
    def alpha_per_test(self):
        return ALPHA / (len(THRESHOLDS) * len(HORIZONS) * 3 * len(REACTIONS)
                        * len(MIN_ADVANCE_S) * self.model_band_scopes)


@dataclass(frozen=True)
class EntryReceipt:
    received_at: float
    ask: float
    size: float


@dataclass(frozen=True)
class Observation:
    market: str
    opened_at: float
    side: str
    decision_at: float
    emitted_at: float
    model_sha256: str
    horizon: int
    probability: float | None
    entry_ask: float
    rebound_observed_at_decision: bool
    # Outcome evidence, not features or a qualification input.
    onset_at: float | None
    confirmed_at: float | None
    observed_through: float | None
    # Actual order-arrival evidence collected after the decision.
    entry: EntryReceipt | None = None


@dataclass(frozen=True)
class Gate:
    scope: Scope
    threshold: float | None
    qualified_through: float
    qualification_markets: frozenset[str]
    status: str


def _finite(x):
    return type(x) in (int, float) and abs(x) <= 1e12 and math.isfinite(x)


def _rows(observations, scope):
    scope.validate()
    rows = sorted(observations, key=lambda r: (r.opened_at, r.market, r.decision_at, r.side))
    seen, openings, market_at = set(), {}, {}
    for r in rows:
        if (not isinstance(r.market, str) or not r.market or r.side not in ("UP", "DOWN")
                or r.model_sha256 != scope.model_sha256 or r.horizon != scope.horizon
                or not all(_finite(t) for t in (r.opened_at, r.decision_at, r.emitted_at, r.entry_ask))
                or not r.opened_at <= r.decision_at <= r.emitted_at < r.opened_at + 900
                or r.decision_at + r.horizon >= r.opened_at + 900
                or not 0 < r.entry_ask < 1 or not scope.band_low <= r.entry_ask < scope.band_high
                or type(r.rebound_observed_at_decision) is not bool
                or (r.probability is not None and (not _finite(r.probability) or not 0 <= r.probability <= 1))):
            raise ValueError("invalid market, forecast clock or producer")
        if r.observed_through is not None and (not _finite(r.observed_through)
                or not r.decision_at <= r.observed_through <= r.opened_at + 900):
            raise ValueError("invalid outcome coverage clock")
        if (r.onset_at is None) != (r.confirmed_at is None):
            raise ValueError("an onset and its separate confirmation must be paired")
        if r.onset_at is not None and (
                not all(_finite(x) for x in (r.onset_at, r.confirmed_at, r.observed_through))
                or not r.opened_at <= r.onset_at < r.confirmed_at <= r.observed_through):
            raise ValueError("invalid outcome onset or confirmation clock")
        if r.entry is not None and (
                not all(_finite(x) for x in (r.entry.received_at, r.entry.ask, r.entry.size))
                or not r.decision_at <= r.entry.received_at < r.opened_at + 900
                or not 0 < r.entry.ask < 1 or r.entry.size <= 0):
            raise ValueError("invalid delayed entry evidence")
        stamp = (r.market, r.side, r.decision_at)
        if (stamp in seen or openings.setdefault(r.market, r.opened_at) != r.opened_at
                or market_at.setdefault(r.opened_at, r.market) != r.market):
            raise ValueError("duplicate or inconsistent market identity")
        seen.add(stamp)
    times = sorted(market_at)
    if any(b < a + 900 for a, b in zip(times, times[1:])):
        raise ValueError("overlapping markets are not independent units")
    return rows


def verdict(row, scope):
    """Classify independent evidence after a warning. Unknown is never a success."""
    if row.rebound_observed_at_decision or (row.onset_at is not None and row.onset_at <= row.emitted_at):
        return "already_developing"
    if row.onset_at is None or row.onset_at > row.decision_at + scope.horizon:
        required = min(row.decision_at + scope.horizon + 10., row.opened_at + 900.)
        return "wrong" if row.observed_through is not None and row.observed_through >= required else "unresolvable"
    arrival = row.emitted_at + scope.delivery_s + scope.reaction_s
    if row.onset_at - row.emitted_at < scope.min_advance_s or arrival >= row.onset_at:
        return "correct_too_late"
    quote = row.entry
    if quote is None or not arrival <= quote.received_at <= arrival + 5 or quote.received_at >= row.onset_at:
        return "correct_entry_unobserved"
    if quote.ask > row.entry_ask or quote.size < 1:
        return "correct_but_unexecutable"
    return "usable_correct"


def _bound(successes, count, alpha):
    return float(beta.ppf(alpha, successes, count - successes + 1)) if successes else 0.


def _select(rows, threshold):
    """Decision-only selection, tie-broken deterministically without outcome fields."""
    chosen = {}
    eligible_rows = 0
    for row in rows:
        if row.rebound_observed_at_decision or row.probability is None or row.probability < threshold:
            continue
        eligible_rows += 1
        existing = chosen.get(row.market)
        if existing is None or (row.emitted_at, -row.probability, row.side) < (
                existing.emitted_at, -existing.probability, existing.side):
            chosen[row.market] = row
    return chosen, eligible_rows


def _measure(rows, scope, threshold):
    all_markets = {r.market for r in rows}
    picked, repeated = _select(rows, threshold)
    states = Counter()
    blocks = {}
    for r in picked.values():
        actual = verdict(r, scope)
        states[actual] += 1
        block = int(r.opened_at // BLOCK_S)
        blocks[block] = blocks.get(block, True) and actual == "usable_correct"
    events = {(r.market, r.side, r.onset_at) for r in rows
              if r.onset_at is not None and r.emitted_at < r.onset_at <= r.decision_at + scope.horizon}
    found = {(r.market, r.side, r.onset_at) for r in picked.values() if verdict(r, scope) == "usable_correct"}
    success, count = states["usable_correct"], len(picked)
    coverage = count / len(all_markets) if all_markets else None
    return {"opportunities": len(rows), "markets": len(all_markets), "called_markets": count,
            "abstained_markets": len(all_markets) - count, "coverage": coverage, "candidate_rows": repeated,
            "repeated_rows_excluded": repeated - count, "statuses": dict(states),
            "usable_precision_all_called": success / count if count else None,
            "usable_precision_lower": _bound(success, count, scope.alpha_per_test) if count else None,
            "called_hour_blocks": len(blocks), "all_usable_hour_blocks": sum(blocks.values()),
            "all_usable_hour_block_lower": (_bound(sum(blocks.values()), len(blocks), scope.alpha_per_test)
                                            if blocks else None),
            "distinct_observed_reversal_events": len(events), "missed_usable_events": len(events - found),
            "usable_recall": len(found) / len(events) if events else None}


def qualify(qualification_rows, scope):
    """Choose on a dedicated held-out qualification phase following calibration."""
    rows = _rows(qualification_rows, scope)
    if not rows:
        raise ValueError("qualification data required")
    report = {cut: _measure(rows, scope, cut) for cut in THRESHOLDS}
    passed = [cut for cut, result in report.items()
              if result["called_markets"] >= MIN_UNIT_MARKETS
              and (result["usable_precision_lower"] or 0.) >= REQUIRED_PRECISION
              and (result["all_usable_hour_block_lower"] or 0.) >= REQUIRED_PRECISION]
    end = max(r.opened_at + 900 for r in rows)
    return Gate(scope, min(passed) if passed else None, end, frozenset(r.market for r in rows),
                "QUALIFIED_FOR_RESEARCH_ONLY" if passed else "INSUFFICIENT_USABLE_PRECISION"), report


def assess(gate, assessment_rows):
    """Apply only the previously qualified fixed threshold to later untouched markets."""
    rows = _rows(assessment_rows, gate.scope)
    if any(r.opened_at < gate.qualified_through or r.market in gate.qualification_markets for r in rows):
        raise ValueError("assessment overlaps the qualification cohort")
    return _measure(rows, gate.scope, gate.threshold if gate.threshold is not None else math.inf)
