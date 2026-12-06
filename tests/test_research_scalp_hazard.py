import gzip
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp_hazard as hazard


def row(t, bid=.39, ask=.40, age=0):
    return {"t": t, "quote_age": age, "ub": bid, "ua": ask, "ubs": 3, "uas": 3,
            "db": 1 - ask, "da": 1 - bid, "dbs": 3, "das": 3}


@pytest.mark.parametrize("exit_bid,kind", [(.49, hazard.TARGET_HIT), (.41, hazard.COMPETING_EXIT)])
def test_target_touch_is_resolved_at_executable_delayed_quote(exit_bid, kind):
    rows = [row(35), row(40), row(45, .49, .50), row(48, .49, .50, age=1),
            row(50, exit_bid, exit_bid + .01)]
    timed = hazard.outcome(rows, [r["t"] for r in rows], "UP", 30, 35, .40, 1, 5)
    assert timed == (20, kind)


def test_gap_censors_and_later_profitable_bids_do_not_relabel_the_window():
    rows = [row(35), row(40), row(65, .49, .50), row(70, .49, .50)]
    seconds, event = hazard.outcome(rows, [r["t"] for r in rows], "UP", 30, 35, .40, 1, 5)
    assert (seconds, event) == (10, hazard.NO_EVENT)
    x, y = hazard.risk_set([{"seconds": seconds, "event": event, "base": [1]}], "base")
    assert not x.size and not y.size
    assert hazard.target_outcome({"seconds": 10, "event": event}, 120) is None


def test_observation_can_bracket_deadline_without_counting_post_deadline_target():
    rows = [row(t) for t in range(35, 330, 6)] + [row(332, .70, .71)]
    assert hazard.outcome(rows, [r["t"] for r in rows], "UP", 30, 35, .40, 1, 5) == (300, hazard.NO_EVENT)


def test_missed_entry_cannot_use_other_side_or_reenter_while_window_is_reserved():
    rows = [row(30), row(35, .40, .41), row(60), row(65), row(360), row(365)]
    market = {"ticker": "X", "opens_at": hazard.contract.TRAIN_START, "fee_multiplier": 1, "rows": rows}
    data, counts = hazard.sample_market(market, 5, {}, {})
    # The first side is UP, and the UP ask moved above its decision limit.
    assert counts == {"quotes": 2, "missed_entry": 1, "fills": 1}
    assert len(data) == 1 and data[0]["base"][3] == 0


def test_competing_risk_probability_does_not_double_count_after_exit():
    p = np.array([[.5, .25, .25], [.5, .25, .25], [.5, .25, .25]])
    assert hazard.cumulative(p) == pytest.approx([.25, .375, .4375])
    assert hazard.target_outcome({"seconds": 120, "event": hazard.COMPETING_EXIT}, 240) == 0


def test_feature_coverage_distinguishes_observed_zero_from_missing():
    key = hazard.contract.INPUTS[0]
    vectors = [dict(base=[1], full=[1] + hazard.contract.vector(values))
               for values in ({key: 0.}, {})]
    report = hazard.feature_coverage([*vectors, dict(base=[1], full=None)])
    assert report["records"] == 3
    assert report["compatible_vectors"] == 2
    assert report["observed_counts"][key] == 1
    assert sum(report["observed_counts"].values()) == 1


def test_models_fit_and_compare_on_disjoint_synthetic_markets():
    pytest.importorskip("sklearn")
    def window(block):
        return [{"ticker": f"{block}-{i}", "event": i % 3, "seconds": 300 if i % 3 == 0 else 40 + i % 4,
                 "base": [.40, .42, .8, 1, 2, 2, .05 * (i % 2), 0],
                 "full": [float(i % 3), .2, float(i % 2)]}
                for i in range(36)]
    result = hazard.evaluate([window(0), window(1), window(2)])
    assert result["split_markets"] == [36, 36, 36]
    assert set(result["models"]) == {"time_base", "kalshi_logistic", "kalshi_boosted",
                                     "multi_engine_logistic", "multi_engine_boosted", "regime_weighted_logistic"}
    for family in result["models"].values():
        report = family["horizons"][300]
        assert report["verified"] == 36 and report["target_events"] == 12
        assert report["all_entry_brier_bounds"] == [report["brier"]] * 2
    assert result["models"]["multi_engine_logistic"]["horizons"][300]["brier"] < result["models"]["time_base"]["horizons"][300]["brier"]


def test_cli_excludes_protected_records_before_payload_is_parsed(tmp_path, monkeypatch, capsys):
    path = tmp_path / "fixture.jsonl.gz"
    with gzip.open(path, "wt") as f:
        f.write('{"opens_at":"' + hazard.contract.TEST_END + '","outcome":INVALID}\n')
    monkeypatch.setattr(sys, "argv", ["hazard", "--kalshi", str(path), "--delay", "5"])
    hazard.main()
    assert json.loads(capsys.readouterr().out)["status"] == "INSUFFICIENT_MARKETS_OR_EVENT_CLASSES"
