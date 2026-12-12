import numpy as np
import research_road90_reversal_events as r


def quote(t, bid=.30):
    return {"t": t, "ub": bid, "ua": bid + .02, "ubs": 20, "uas": 20, "quote_age": 0}


def test_onset_precedes_absolute_confirmation_and_gap_never_bridges_events():
    sequence = [quote(t, .30 if t < 44 else .27 if t < 47 else .271 if t < 50 else .295)
                for t in range(30, 54)]
    points = r.continuous_points(sequence, "UP")[0]
    assert r.reversals(points) == [r.Reversal(47, 50)]
    separated = r.continuous_points([row for row in sequence if not 43 <= row["t"] <= 49], "UP")
    assert len(separated) == 2 and not any(r.reversals(group) for group in separated)


def test_post_onset_alert_and_repeat_never_earn_advance_credit():
    rows = [quote(t) for t in range(10, 106)]
    times = [x["t"] for x in rows]
    e = r.Reversal(66, 70)
    common = {"ticker": "A", "side": "UP", "segment": 0, "ask": .32, "horizon": 35, "multiplier": 1.,
              "rows": rows, "times": times, "labels": {"rise": 1}, "developing": False}
    trial = [{**common, "decision": 35, "event": e},
             {**common, "decision": 50, "event": e},
             {**common, "decision": 66, "event": None, "developing": True}]
    report = r.warning_report(trial, np.ones(3), .65, 2)
    assert report["warnings"] == {"distinct_advance_warning": 1, "repeated_event_warning": 1,
                                   "developing_or_post_onset": 1}
    assert report["usable_with_observed_entry_by_reaction"][15] == 1
    assert report["advance_seconds_median"] == 31 and report["missed_events"] == 0


def test_extreme_price_bands_keep_fractional_cents():
    assert r.price_band(.001) == "at_most_0.1c"
    assert r.price_band(.005) == "0.1_to_0.5c"
    assert r.price_band(.0075) == "above_0.5_below_1c"
    assert r.price_band(.01) == "1_to_10c"


def test_official_settlement_turn_never_accepts_spot_proxies_or_postdecision_reference():
    pin = "a" * 64
    common = {"ticker": "KXBTC15M-A", "rule_sha256": pin, "source": "CF_BENCHMARKS_BRTI"}
    reference = {**common, "event": 75, "receipt": 76, "value": 100}
    settlement = {**common, "close": 900, "receipt": 905, "verified": True, "average_seconds": 60,
                  "outcome": "DOWN", "strike_type": "greater_or_equal", "strike": 100}
    assert r.official_settlement_turn(reference, settlement, 80, "DOWN", pin) == 1
    assert r.official_settlement_turn({**reference, "source": "COINBASE"}, settlement, 80, "DOWN", pin) is None
    assert r.official_settlement_turn({**reference, "receipt": 81}, settlement, 80, "DOWN", pin) is None
    assert r.official_settlement_turn(reference, {**settlement, "receipt": 899}, 80, "DOWN", pin) is None
