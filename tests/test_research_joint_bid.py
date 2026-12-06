import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_joint_bid as joint  # noqa: E402


def sample(count, future=.25):
    return {h: [{"ticker": str(idx), "side": "UP", "decision_epoch": idx, "ask": .30,
                 "bid": .29, "future": future, "fee_multiplier": 1., "status": "observed"}
                for idx in range(count)] for h in joint.HORIZONS}


def test_joint_calibration_uses_the_worst_horizon_and_one_vote_per_market():
    train, cal = sample(10), sample(10)
    cal[300][0]["future"] = .45
    cal[180][1]["future"] = .45
    for _ in range(20):
        cal[60].append(dict(cal[60][2]))
    model = joint.fit(train, cal)
    assert model["uniform_pad"] == pytest.approx(.20)
    assert model["conditional_pad"] == pytest.approx(10.)
    assert joint.forecast(model, cal[60][0], 60) == pytest.approx([.05, .25, .45])


def test_coverage_is_shared_by_market_and_waits_are_reported():
    model = joint.fit(sample(10), sample(10))
    test = sample(10)
    test[300][0]["future"] = .20
    test[180][1].update(future=None, status="horizon_bid_unobserved")
    results = joint.score(model, test)
    assert results["conditional"]["markets_covered_on_all_observed_horizons"] == 9
    assert results["conditional"]["horizons"][180]["observations"] == 9
    assert results["entry"]["conditional_floor"]["counts"] == {"wait": 10}


def test_selection_uses_frozen_floor_and_penalizes_missing_exits():
    model = joint.fit(sample(10, .70), sample(10, .70))
    test = sample(3, .33)
    test[60][0].update(future=None, status="horizon_bid_unobserved")
    test[60][1].update(future=None, status="entry_limit_missed")
    test[60][2]["future"] = .15
    result = joint.score(model, test)["entry"]["conditional_floor"]
    assert result["counts"] == {"horizon_bid_unobserved": 1, "entry_limit_missed": 1,
                                "observed": 1, "not_profitable": 1}
    assert result["net_lower_bound_per_opportunity"] == pytest.approx(-.5 / 3)
    assert result["max_drawdown_on_conservative_path"] == pytest.approx(.5)


def test_every_horizon_requires_distinct_fit_and_calibration_markets():
    training, calibration = sample(10), sample(10)
    calibration[180].pop()
    with pytest.raises(ValueError, match="180 seconds"):
        joint.fit(training, calibration)
