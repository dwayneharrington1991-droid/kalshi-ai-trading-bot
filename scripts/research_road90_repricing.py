"""Exchange-to-Kalshi repricing delay (R90-236 / command 90216). DESCRIPTIVE MEASUREMENT ONLY.

Question: does a venue's 1-second move precede the matching Kalshi mid move by L seconds?
- Inputs are 1-second grids (venue last price; Kalshi mid). Sub-second lags are NOT measurable from 1-second venue
  rows and are reported as unsupported, never interpolated.
- Lags: every integer 1..120 s (none skipped). Correlation of venue return at t with Kalshi return at t+L.
- Multiple comparisons: Bonferroni over all lags tested (alpha 0.05, two-sided).
- Serial correlation: the threshold uses n effective = n / (1 + 2*L_block) with a block of 10 s, which is conservative.
- Receipt latency: each venue's median (receipt - exchange timestamp) is reported so a lead is not mistaken for a
  faster network path. A lead is reported only when the venue's median latency difference is under 1 s.
Nothing here is fitted, tuned or used for a forecast. Protected outcomes are not used to choose lags or thresholds.
"""
from __future__ import annotations

import math
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_venue_leadlag as VL  # noqa: E402

LAGS_S = list(range(1, 121))   # every integer second, 1..120 (pre-registered 90218)
BLOCK_S = 10
ALPHA = 0.05
UNSUPPORTED = [0.1, 0.25, 0.5]   # sub-second lags: not measurable from 1-second rows


def threshold(n_pairs: int, m: int) -> float:
    """Two-sided Bonferroni z over m lags, with serial-correlation-reduced effective n."""
    z = statistics.NormalDist().inv_cdf(1 - ALPHA / (2 * m))
    n_eff = max(1.0, n_pairs / (1 + 2 * BLOCK_S))
    return z / math.sqrt(n_eff)


def delay_profile(venue_px: list, kalshi_mid: list, n_tests: int = None) -> dict:
    rv = VL.returns(venue_px)
    rk = VL.returns(kalshi_mid)
    prof = {}
    for L in LAGS_S:
        c, n = VL.corr_at(rv, rk, L)
        prof[L] = {"corr": None if c is None else round(c, 4), "n": n}
    m = n_tests if n_tests else len(LAGS_S)   # Bonferroni over every test run (lags x venues)
    sig = {}
    for L, v in prof.items():
        if v["corr"] is not None:
            sig[L] = abs(v["corr"]) > threshold(v["n"], m)
    significant = [L for L in sig if sig[L]]
    best = max(significant, key=lambda L: abs(prof[L]["corr"])) if significant else None
    return {"profile": prof, "significant_lags": significant, "best_lag_s": best,
            "unsupported_lags_s": UNSUPPORTED,
            "verdict": "venue_leads_kalshi" if best is not None and prof[best]["corr"] > 0 else
                       ("no_clear_delay" if best is None else "venue_negatively_related")}


def receipt_latency_median(pairs: list) -> float | None:
    """pairs: (exchange_ts, received_ts). Median network/receipt delay in seconds."""
    d = sorted(r - e for e, r in pairs if r >= e)
    return statistics.median(d) if d else None
