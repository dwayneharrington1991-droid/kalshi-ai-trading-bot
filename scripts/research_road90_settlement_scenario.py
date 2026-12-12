"""Independent arithmetic model for an explicitly supplied averaging settlement rule.

This module makes no assumption about the active market's terms or its index provider.
A study must pin the official rule and index identity before using the result as an
official-reference scenario. Output is a distribution assumption, not calibration.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

SHA = re.compile("[0-9a-f]{64}")


@dataclass(frozen=True)
class Rule:
    ticker: str
    official_index: str
    rule_sha256: str
    close: int
    strike: float
    operator: str
    sample_count: int
    sample_step_s: int
    last_sample_offset_s: int


@dataclass(frozen=True)
class Tick:
    index: str
    event_t: int
    receipt_t: float
    price: float


def _number(value):
    return type(value) in (int, float) and abs(value) < 1e12 and math.isfinite(value)


def estimate(rule, *, decision, reference, average_ticks, sigma_per_sqrt_sec,
             drift_per_second=0., proxy_index=None, max_age_s=5.):
    """Project the final mean for a scenario with independent Brownian price increments."""
    if (not isinstance(rule.rule_sha256, str) or not SHA.fullmatch(rule.rule_sha256)
            or not rule.ticker or not rule.official_index or type(rule.close) is not int
            or not _number(rule.strike) or rule.strike <= 0
            or rule.operator not in ("greater", "greater_or_equal")
            or type(rule.sample_count) is not int or not 1 <= rule.sample_count <= 900
            or type(rule.sample_step_s) is not int or not 1 <= rule.sample_step_s <= 60
            or type(rule.last_sample_offset_s) is not int or not 0 <= rule.last_sample_offset_s <= rule.sample_step_s):
        raise ValueError("invalid pinned rule assumptions")
    if (not all(_number(x) for x in (decision, sigma_per_sqrt_sec, drift_per_second, max_age_s))
            or not decision < rule.close or sigma_per_sqrt_sec < 0 or not 0 < max_age_s <= 5.):
        raise ValueError("invalid scenario clock, drift or volatility")
    if proxy_index is not None and (not isinstance(proxy_index, str) or not proxy_index
                                   or proxy_index == rule.official_index):
        raise ValueError("proxy identity must differ from the official index")
    index = proxy_index or rule.official_index

    def valid(tick):
        return (tick.index == index and type(tick.event_t) is int
                and _number(tick.receipt_t) and tick.event_t <= tick.receipt_t <= decision
                and _number(tick.price) and tick.price > 0)

    if not valid(reference) or decision - reference.event_t > max_age_s:
        return {"status": "UNAVAILABLE_STALE_OR_INVALID_REFERENCE", "p_up": None}
    end = rule.close - rule.last_sample_offset_s
    grid = tuple(range(end - (rule.sample_count - 1) * rule.sample_step_s, end + 1, rule.sample_step_s))
    known_grid = {t for t in grid if t <= decision}
    known = {}
    for tick in average_ticks:
        if not valid(tick) or tick.event_t not in known_grid or tick.event_t in known:
            return {"status": "UNAVAILABLE_INVALID_AVERAGE_SAMPLE", "p_up": None}
        if tick.event_t > reference.event_t or (tick.event_t == reference.event_t and tick.price != reference.price):
            return {"status": "UNAVAILABLE_INCONSISTENT_REFERENCE", "p_up": None}
        known[tick.event_t] = tick.price
    if known.keys() != known_grid:
        return {"status": "UNAVAILABLE_INCOMPLETE_OBSERVED_AVERAGE", "p_up": None}
    future = [t - reference.event_t for t in grid if t > decision]
    n = rule.sample_count
    expected = (sum(known.values()) + sum(reference.price + drift_per_second * t for t in future)) / n
    # Cov(B(u), B(v)) = min(u,v); the ordered prefix formula avoids a dense matrix.
    variance_time = sum(t * (2 * (len(future) - i) - 1) for i, t in enumerate(future)) / n**2
    sigma = sigma_per_sqrt_sec * math.sqrt(variance_time)
    if sigma:
        p = .5 * math.erfc((rule.strike - expected) / (math.sqrt(2) * sigma))
    else:
        p = float(expected >= rule.strike if rule.operator == "greater_or_equal" else expected > rule.strike)
    return {"status": "RESEARCH_SCENARIO", "reference_kind": "proxy" if proxy_index is not None else "official_index",
            "ticker": rule.ticker, "rule_sha256": rule.rule_sha256, "index": index, "observed_sample_count": len(known),
            "projected_mean": expected, "projected_standard_deviation": sigma, "p_up": p, "calibrated": False}
