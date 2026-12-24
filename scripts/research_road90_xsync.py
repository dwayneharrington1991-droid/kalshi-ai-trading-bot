"""Cross-exchange timestamp synchronisation and normalised move comparison (R90-205). Research only, causal.

Inputs are (received_at_seconds, price) series for an external BTC venue and (received_at, probability) for Kalshi.
Everything uses receipt time on this machine (the only clock common to every feed here); exchange timestamps are not
trusted for alignment. A value is used only if it was received at or before the decision time and is no older than
the staleness limit. Stale or missing inputs return None (never zero, never interpolated forward).

Normalisation: BTC moves are expressed as log returns in basis points; Kalshi moves in cents of probability. The two
are never compared in raw units, and the comparison is reported with both sides' lookback so it can be audited.
"""
from __future__ import annotations

import bisect
import math

MAX_EXTERNAL_AGE_S = 5.0    # external price older than this is stale
MAX_KALSHI_AGE_S = 10.0     # matches the dataset quote-age limit
LOOKBACK_S = 60.0


def latest_at(series: list, t: float, max_age_s: float):
    """Most recent (received, value) with received <= t and t - received <= max_age_s; else None.
    `series` must be sorted by received time."""
    times = [r for r, _ in series]
    i = bisect.bisect_right(times, t) - 1
    if i < 0:
        return None
    received, value = series[i]
    if t - received > max_age_s:
        return None
    return received, value


def btc_log_return_bps(ext: list, t: float, lookback_s: float = LOOKBACK_S):
    """Log return of the external price over the lookback, both ends causal. None when either end is missing."""
    now = latest_at(ext, t, MAX_EXTERNAL_AGE_S)
    then = latest_at(ext, t - lookback_s, MAX_EXTERNAL_AGE_S)
    if now is None or then is None or then[1] <= 0 or now[1] <= 0:
        return None
    return 1e4 * math.log(now[1] / then[1])


def kalshi_move_cents(kal: list, t: float, lookback_s: float = LOOKBACK_S):
    """Change in the Kalshi probability over the lookback, in cents. None when either end is missing."""
    now = latest_at(kal, t, MAX_KALSHI_AGE_S)
    then = latest_at(kal, t - lookback_s, MAX_KALSHI_AGE_S)
    if now is None or then is None:
        return None
    return round(100.0 * (now[1] - then[1]), 4)


def lag_gap_bps(ext: list, kal: list, t: float, lookback_s: float = LOOKBACK_S):
    """Comparable gap: the external move that Kalshi has not yet priced, in basis points, using a fixed
    probability-to-BTC mapping is NOT assumed here. Returned instead as the two normalised moves so a downstream
    model learns the relation from data. None if either move is missing."""
    btc = btc_log_return_bps(ext, t, lookback_s)
    kal_c = kalshi_move_cents(kal, t, lookback_s)
    if btc is None or kal_c is None:
        return None
    return {"btc_return_bps": round(btc, 4), "kalshi_move_cents": kal_c}


def sync_report(ext: list, kal: list, t: float):
    """Per decision: the receipt ages used, so every alignment can be audited afterwards."""
    now_e = latest_at(ext, t, MAX_EXTERNAL_AGE_S)
    now_k = latest_at(kal, t, MAX_KALSHI_AGE_S)
    return {
        "external_age_s": round(t - now_e[0], 3) if now_e else None,
        "kalshi_age_s": round(t - now_k[0], 3) if now_k else None,
    }
