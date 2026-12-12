"""Objective, causal setup detectors for ROAD TO 90 (development diagnostics; no live use).

Every detector reads only decision-time fields of a candidate row (quotes observed at or before t and the
prior 120 s of exit bids). None reads a label. Thresholds are fixed before evaluation and are not tuned on
the holdout.

Detectors (YES/NO handled identically on each side's own book):
  momentum_continuation  : 60 s and 120 s price change both >= +2c
  failed_breakout        : exit bid is >= 2c below its prior 120 s high (rejection from the high)
  liquidity_sweep_recovery: exit bid is >= 3c above its prior 120 s low (recovery after a downward sweep)
  volatility_compression : 120 s range <= 2c
Baselines: base_rate (flag everything) and momentum_60s_rule (mom_60s >= +2c).
"""
from __future__ import annotations

from typing import Callable


CENT = 10_000  # one cent in millionths of a dollar


def _c(x: float) -> int:
    """Price in millionths of a dollar (integer). Compares thresholds without float error and keeps
    sub-cent differences such as 2.1 cents distinct from 2 cents."""
    return round(x * 1_000_000)


def _get(row, key):
    v = row.get(key)
    return v


def momentum_continuation(r) -> bool | None:
    m60, m120 = _get(r, "mom_60s"), _get(r, "mom_120s")
    if m60 is None or m120 is None:
        return None
    return _c(m60) >= 2 * CENT and _c(m120) >= 2 * CENT


def failed_breakout(r) -> bool | None:
    hi, bid = _get(r, "max_bid_120s"), _get(r, "exit_bid_now")
    if hi is None or bid is None:
        return None
    return (_c(hi) - _c(bid)) >= 2 * CENT


def liquidity_sweep_recovery(r) -> bool | None:
    lo, bid = _get(r, "min_bid_120s"), _get(r, "exit_bid_now")
    if lo is None or bid is None:
        return None
    return (_c(bid) - _c(lo)) >= 3 * CENT


def volatility_compression(r) -> bool | None:
    rng = _get(r, "range_120s")
    if rng is None:
        return None
    return _c(rng) <= 2 * CENT


def momentum_60s_rule(r) -> bool | None:
    m60 = _get(r, "mom_60s")
    if m60 is None:
        return None
    return _c(m60) >= 2 * CENT


DETECTORS: dict[str, Callable] = {
    "momentum_continuation": momentum_continuation,
    "failed_breakout": failed_breakout,
    "liquidity_sweep_recovery": liquidity_sweep_recovery,
    "volatility_compression": volatility_compression,
    "baseline_momentum_60s_rule": momentum_60s_rule,
    "baseline_base_rate": lambda r: True,
}


def evaluate(rows: list, label_key: str) -> dict:
    """Hit rate when a detector fires vs when it does not, over rows that carry the label and the feature."""
    out = {}
    labeled = [r for r in rows if label_key in r]
    base = sum(r[label_key] for r in labeled) / len(labeled) if labeled else None
    for name, fn in DETECTORS.items():
        fired, not_fired = [], []
        for r in labeled:
            f = fn(r)
            if f is None:
                continue
            (fired if f else not_fired).append(r[label_key])
        n_f, n_n = len(fired), len(not_fired)
        hit_f = sum(fired) / n_f if n_f else None
        hit_n = sum(not_fired) / n_n if n_n else None
        out[name] = {
            "fired_n": n_f, "fired_hit_rate": None if hit_f is None else round(hit_f, 3),
            "not_fired_n": n_n, "not_fired_hit_rate": None if hit_n is None else round(hit_n, 3),
            "lift_vs_base_rate": None if (hit_f is None or not base) else round(hit_f / base, 3),
            "base_rate": None if base is None else round(base, 3),
        }
    return out
