"""Insufficient-sample reporting per price range and per window (DEVELOPMENT ONLY).

Cells are (price range, window_s). A cell with fewer than MIN_N events reports INSUFFICIENT and NO rate.
Price ranges match research_road90_cohorts (extreme_low, ordinary, extreme_high) refined by 0.10-0.30 and 0.70-0.90.
"""
from __future__ import annotations

MIN_N = 100
RANGES = [("extreme_low", 0.0, 0.10), ("low", 0.10, 0.30), ("mid", 0.30, 0.70), ("high", 0.70, 0.90),
          ("extreme_high", 0.90, 1.0001)]


def range_of(price: float) -> str:
    for name, lo, hi in RANGES:
        if lo <= price < hi:
            return name
    raise ValueError(f"price {price} outside (0, 1)")


def report(events: list, min_n: int = MIN_N) -> dict:
    cells = {}
    for e in events:
        if e.get("warn_price") is None or e.get("window_s") is None:
            continue
        key = f"{range_of(float(e['warn_price']))}|{int(e['window_s'])}s"
        c = cells.setdefault(key, {"n": 0, "moved": 0})
        c["n"] += 1
        c["moved"] += 1 if e.get("status") == "MOVED" else 0
    out = {}
    for key, c in sorted(cells.items()):
        if c["n"] < min_n:
            out[key] = {"n": c["n"], "verdict": "INSUFFICIENT", "moved_rate": None}
        else:
            out[key] = {"n": c["n"], "verdict": "COMPUTED", "moved_rate": round(c["moved"] / c["n"], 4)}
    return {"min_n": min_n, "cells": out}
