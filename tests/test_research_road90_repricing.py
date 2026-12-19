"""Repricing delay measurement (90216): recovers a KNOWN 5-second venue-to-Kalshi delay; no delay for independent series."""
import math
import random
import research_road90_repricing as RP


def _walk(n, rng):
    x = [100.0]
    for _ in range(n):
        x.append(x[-1] * math.exp(0.002 * rng.gauss(0, 1)))
    return x


def test_known_delay_is_recovered():
    rng = random.Random(11)
    n = 6000
    venue = _walk(n, rng)
    shocks = [math.log(venue[i + 1] / venue[i]) for i in range(n)]
    kalshi = [50.0]
    for i in range(n):
        s = shocks[i - 5] if i >= 5 else 0.0
        kalshi.append(kalshi[-1] * math.exp(s + 0.001 * rng.gauss(0, 1)))
    prof = RP.delay_profile(venue, kalshi)
    assert prof["best_lag_s"] == 5
    assert prof["verdict"] == "venue_leads_kalshi"
    assert 0.1 in prof["unsupported_lags_s"]   # sub-second lags are stated unsupported, not measured


def test_independent_series_report_no_delay():
    rng = random.Random(5)
    venue = _walk(3000, rng)
    kalshi = _walk(3000, random.Random(99))
    assert RP.delay_profile(venue, kalshi)["verdict"] == "no_clear_delay"


def test_receipt_latency_median():
    assert RP.receipt_latency_median([(10.0, 10.4), (11.0, 11.6), (12.0, 12.5)]) == 0.5
