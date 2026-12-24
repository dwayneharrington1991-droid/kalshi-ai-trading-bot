"""Venue lead-lag measurement (R90-236): recovers a KNOWN synthetic lead and reports no lead for independent series."""
import math
import random
import research_road90_venue_leadlag as VL


def _series(n, seed, lead_of=None, lag=0):
    rng = random.Random(seed)
    base = [0.0]
    for _ in range(n):
        base.append(base[-1] + rng.gauss(0, 1))
    return base


def test_known_lead_is_recovered():
    rng = random.Random(1)
    n = 1200
    lead = [rng.gauss(0, 1) for _ in range(n)]
    # venue A moves first; venue B repeats A's move 2 seconds later plus noise
    a = [100.0]
    b = [100.0]
    for i in range(n):
        a.append(a[-1] * math.exp(0.001 * lead[i]))
    for i in range(n):
        shock = lead[i - 2] if i >= 2 else 0.0
        b.append(b[-1] * math.exp(0.001 * (shock + 0.3 * rng.gauss(0, 1))))
    ra = VL.returns(list(a))
    rb = VL.returns(list(b))
    prof = VL.pair_profile(ra, rb)
    assert prof["verdict"] == "A_leads_B"
    assert prof["peak_lag_s"] == 2


def test_independent_series_report_no_clear_lead():
    rng = random.Random(7)
    a = [100.0]
    b = [100.0]
    for _ in range(1500):
        a.append(a[-1] * math.exp(0.001 * rng.gauss(0, 1)))
        b.append(b[-1] * math.exp(0.001 * rng.gauss(0, 1)))
    prof = VL.pair_profile(VL.returns(a), VL.returns(b))
    assert prof["verdict"] == "no_clear_lead"


def test_stale_values_are_not_forward_filled_beyond_limit():
    g = VL.grid({0: 1.0, 1: 1.1}, 0, 10)
    assert g[1] == 1.1 and g[6] == 1.1 and g[7] is None


def test_short_capture_gives_no_verdict():
    rng = random.Random(3)
    a = [100.0]; b = [100.0]
    for _ in range(300):
        a.append(a[-1] * math.exp(0.001 * rng.gauss(0, 1)))
        b.append(b[-1] * math.exp(0.001 * rng.gauss(0, 1)))
    assert VL.pair_profile(VL.returns(a), VL.returns(b))["verdict"] == "insufficient_data"
