from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_lower_price_scalps as study


def quote(t, bid, ask, *, age=0, down=.80):
    return {"t": t, "ub": bid, "ua": ask, "ubs": 3, "uas": 3, "db": down - .01, "da": down,
            "dbs": 3, "das": 3, "quote_age": age, "ref": 100000, "strike": 99000, "ref_age": age}


def market(rows):
    return {"ticker": "TEST", "opens_at": study.contract.TRAIN_START, "rows": rows, "fee_multiplier": 1}


def test_price_band_is_chosen_before_reaction_and_hard_ceiling():
    assert [study.entry_band(p) for p in (.19, .20, .40, .41, .65, .66, .70, .71)] == [
        None, "20-40", "20-40", "41-50", "51-65", "66-70", "66-70", None,
    ]
    rows = [quote(90, .29, .30), quote(95, .28, .29, age=1), quote(96, .33, .34), quote(450, .70, .71)]
    (context, *args), = study.opportunities(market(rows), 5)
    assert context["band"] == "20-40" and context["ask"] == .30
    outcome = study.replay(context, *args, 120, 5, 5, "target_table")
    assert outcome["entry"] == "MISSED" and outcome["net"] == 0


def test_target_touch_can_lose_money_when_exit_liquidity_deteriorates():
    rows = [quote(90, .29, .30), quote(95, .29, .30), quote(100, .40, .41),
            quote(105, .41, .42, age=1), quote(106, .31, .32)]
    (ctx, *args), = study.opportunities(market(rows), 5)
    result = study.replay(ctx, *args, 120, 5, 5, "target_table")
    assert result["entry"] == "FILLED" and result["hit"] is False
    assert result["net"] == pytest.approx(-.03)
    unknown = study.replay(ctx, *args[:-1], None, 120, 5, 5, "target_table")
    assert unknown["hit"] is None and unknown["entry"] == "UNVERIFIABLE"
    assert study.economics([result, unknown], 2)["profitable_fraction_bounds"] == [0., .5]


def test_band_counterfactual_selects_before_fill_and_never_reserves_two_sides():
    rows = [quote(90, .34, .35, down=.65), quote(95, .35, .36, down=.64)]
    (base, *_), = study.opportunities(market(rows), 5)
    (other, *rest), = study.opportunities(market(rows), 5, only_band="51-65")
    assert base["side"] == "UP"
    assert other["side"] == "DOWN" and other["ask"] == .65 and rest[-1] == (95, .64)


def test_future_outcomes_cannot_pass_earlier_profit_gate(monkeypatch):
    def rows(tag, profit):
        return [{"ticker": f"{tag}{i}", "band": "20-40", "entry": "FILLED", "net": profit,
                 "lower": profit, "hit": profit > 0, "time_hit": None} for i in range(12)]

    monkeypatch.setattr(study, "train_predict", lambda train, cal, test, fields: [np.full(len(cal), .9), np.full(len(test), .9)])
    report = study.reports([rows("train", .2), rows("cal", -.1), rows("test", .9)])
    result = report["bands"]["20-40"]["candidates"]["transitions"]["thresholds"]["0.85"]
    assert result["positive_calibration_gate"] is False
    assert result["later"]["selected"] == 0


def test_transition_inputs_ignore_future_and_stale_historical_quotes():
    rows = [quote(t, .29, .30) for t in (30, 40, 50)] + [quote(60, .35, .36, age=6)]
    rows += [quote(t, .29, .30) for t in (70, 80, 90)] + [quote(91, .50, .51)]
    ctx, *_ = next(study.opportunities(market(rows), 5))
    assert ctx["features"]["ask"] == .30
    assert "failed_breakout" not in ctx["features"] and "volatility_ratio" not in ctx["features"]
    assert ctx["features"]["bid_acceleration"] == 0


def test_pressure_requires_both_complete_receipt_windows_and_ignores_future():
    quotes = [(t, 100 + t / 100, 1 if t <= 20 else 3, 1) for t in range(1, 31)]
    cb = study.FlowHistory([*quotes, (31, 10_000, 1000, 0)])
    kr = study.FlowHistory(quotes)
    result = study.flow_features({"coinbase": cb, "kraken": kr}, 30, "UP", -.01)
    assert result["coinbase_pressure_acceleration"] == pytest.approx(.5)
    assert result["price_move_disagreement"] == 0
    assert result["flow_bid_divergence"] == pytest.approx(.1)
    gap = study.FlowHistory([q for q in quotes if q[0] != 25])
    assert study.flow_features({"coinbase": cb, "kraken": gap}, 30, "UP", -.01) == {}
