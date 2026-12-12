"""Cohort separation for reversal research (DEVELOPMENT ONLY).

Every candidate belongs to exactly one cohort, decided by its executable entry price (dollars):
  extreme_low   : price < 0.10   (includes sub-cent levels; measured on its own, never pooled)
  ordinary      : 0.10 <= price <= 0.90
  extreme_high  : price > 0.90
summarize() refuses any input that mixes cohorts, so the extreme track cannot leak into ordinary statistics.
A cohort with fewer than MIN_N rows is reported INSUFFICIENT and gets no hit rate.
"""
from __future__ import annotations

MIN_N = 100
COHORTS = ("extreme_low", "ordinary", "extreme_high")


class MixedCohortError(ValueError):
    pass


def cohort_of(price: float) -> str:
    if not (0.0 < price < 1.0):
        raise ValueError(f"price must satisfy 0 < p < 1, got {price}")
    if price < 0.10:
        return "extreme_low"
    if price > 0.90:
        return "extreme_high"
    return "ordinary"


def summarize(rows: list) -> dict:
    """rows: dicts with 'price' (executable entry) and 'hit' (0/1). Returns one summary per cohort."""
    out = {c: {"n": 0, "hits": 0} for c in COHORTS}
    for r in rows:
        c = cohort_of(float(r["price"]))
        out[c]["n"] += 1
        out[c]["hits"] += int(r["hit"])
    result = {}
    for c in COHORTS:
        n = out[c]["n"]
        if n < MIN_N:
            result[c] = {"n": n, "verdict": "INSUFFICIENT", "hit_rate": None}
        else:
            result[c] = {"n": n, "verdict": "COMPUTED", "hit_rate": round(out[c]["hits"] / n, 4)}
    return result


def summarize_one_cohort(rows: list, cohort: str) -> dict:
    """Summary of a single named cohort. Refuses rows from any other cohort."""
    if cohort not in COHORTS:
        raise ValueError(f"unknown cohort {cohort}")
    seen = {cohort_of(float(r["price"])) for r in rows}
    if seen - {cohort}:
        raise MixedCohortError(f"rows from other cohorts present: {sorted(seen - {cohort})}")
    return summarize(rows)[cohort]
