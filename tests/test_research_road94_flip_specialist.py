from dataclasses import replace

import numpy as np
import pytest

from research_road94_flip_roster import preview, with_lead
from research_road94_flip_specialist import State, band, liquidity_features, pair_events
from research_road94_flip_v0_audit import published_arithmetic, two_sided_outcome
from research_road94_selective import Row


def test_fade_of_one_ask_does_not_supply_an_opposite_bid():
    own = np.array([[.57, .61], [.53, .58], [.51, .56]])
    other = np.array([[.35, .43], [.36, .43], [.39, .44]])
    assert two_sided_outcome(own, other, 2) == (True, False)
    other[-1, 0] = np.nan
    assert two_sided_outcome(own, other, 2) == (True, None)
    assert published_arithmetic()[15]["precision"] * 100 == pytest.approx(83.55, abs=.005)


def test_changed_quote_level_does_not_count_as_replenishment():
    hist = np.tile([.23, .24, 10., 10., 30., 30., 0.], (46, 1))
    hist[-1, 0] = .235
    hist[-1, 2] = 100.
    assert liquidity_features(hist)[8] == 0.
    hist[-1, 0] = .23
    assert liquidity_features(hist)[8] > 2.
    assert band(.001) == "≤0.1%" and band(.015) == "1–3%"


def test_match_uses_same_market_band_and_no_unobserved_controls():
    features = (.24, .25, .01)
    invalid = State(1, "UP", 100, features, None, None, False, False)
    valid = replace(invalid, decision=110, available=True)
    case = replace(invalid, decision=400, onset=418)
    matched, considered = pair_events([invalid, valid, case], 10)
    assert considered == 1 and matched == [(case, valid)]
    assert pair_events([replace(valid, side="DOWN"), case], 10) == ([], 1)


def test_research_preview_preserves_low_price_and_requires_both_times():
    text = preview("UP", .001, .153, 13., 32.)
    assert text.splitlines() == ["RESEARCH ONLY · FLIP WARNING — UP",
                                 "0.1% | Dynamic target 15.3%",
                                 "Estimated onset 13s | Time to target 32s"]
    assert preview("UP", .001, .153, 40., 32.) is None
    assert preview("UP", .001, None, 13., 32.) is None


def test_shorter_lead_never_converts_missing_outcome_to_success():
    row = Row("M", 1., 100, "UP", (1.,), .6, (1, 1, 0, None), None, None, None, 8.)
    assert with_lead(row, 5).usable is None
    assert with_lead(row, 10).usable == 0


def test_small_dynamic_appreciation_works_without_a_full_reversal_or_settlement_label():
    from research_road90_dynamic_flip import Sample
    from research_road90_reversal_events import Point
    from research_road94_flip_appreciation import classify_appreciation, economic_target

    tape = []
    for second in range(31):
        bid, ask = (.01, .02) if second < 19 else (.12, .13)
        tape.append({"t": float(second), "receipt_t": float(second), "quote_age": 0.,
                     "ub": bid, "ua": ask, "ubs": 3., "uas": 3.})
    path = tuple(Point(q["t"], q["t"], q["ub"], q["ua"], 3, 3) for q in tape[1:])
    sample = Sample("market", 1900000000., "UP", 0, 0, 30, .02, .01, (), path, None, False, True, 1.)
    timings = [q["t"] for q in tape]
    assert economic_target(.02, .09, 1., 0.)
    row = classify_appreciation(sample, tape, timings, .09, 5, 0.)
    assert row.usable == 1
    assert row.lead == 12.
    assert row.eta == 24.
    assert row.net == pytest.approx(.08)
    with_slippage = classify_appreciation(sample, tape, timings, .09, 5, .005)
    assert with_slippage.usable == 1
    assert with_slippage.net < row.net
