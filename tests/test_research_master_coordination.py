from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_master_coordination as study  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def inputs(prefix, n, start):
    opens = start + np.arange(n) * 900
    rng = np.random.default_rng(48)
    features = rng.normal(size=(n, 2))
    ask = .32 + rng.random(n) * .25
    net = .04 * features[:, 0] - .01
    return study.Dataset(np.asarray([f"{prefix}{i}" for i in range(n)]), opens, opens + 500,
                         np.column_stack((ask - .02, ask)), features, net)


def test_mature_whole_market_out_of_fold_and_future_data_does_not_change_earlier_folds(monkeypatch):
    fit = inputs("fit", 120, 0)
    fit.known[0] = fit.opens[-1] + 600
    original = study.base_forecasts
    recorded = []

    def spy(fit, assessment, train, assess):
        assert max(fit.known[train]) < min(assessment.opens[assess])
        assert set(fit.markets[train]).isdisjoint(assessment.markets[assess])
        assert not train[0]
        recorded.append((train.copy(), assess.copy()))
        return original(fit, assessment, train, assess)

    monkeypatch.setattr(study, "base_forecasts", spy)
    first, _ = study.chronological_oof(fit)
    assert len(recorded) == 2
    earliest = recorded[0][1]
    fit.net[90:] += 1
    second, _ = study.chronological_oof(fit)
    np.testing.assert_allclose(first[earliest], second[earliest])


def test_policies_keep_unknown_outcomes_and_match_opportunities():
    fit, cal = inputs("fit", 128, 0), inputs("cal", 32, 130 * 900)
    cal.net[-1] = np.nan
    report = study.compare(fit, cal, {"A": "a", "B": "b"})
    assert report["common_calibration_rows"] == 32
    assert report["comparisons"]["price_plus_A"]["loss"]["mae"] < report["comparisons"]["price_only"]["loss"]["mae"]
    assert report["comparisons"]["without_A"]["loss"]["known_rows"] == 31
    assert report["engine_agreement"]["A:B"]["markets"] == 31
    everyone = np.ones(32)
    outcomes = study.selection(cal, everyone, np.zeros(32))["0.0"]["all"]
    assert outcomes["pnl_unresolved"] == 1
    assert outcomes["eligible"] == outcomes["selected"] == 32
    assert outcomes["profitable_fraction_bounds"][1] > outcomes["profitable_fraction_bounds"][0]
    assert outcomes["conservative_net_delta_per_eligible_ci95"] is not None
    reference_only = np.zeros(32)
    reference_only[-1] = 1
    downside = study.selection(cal, np.zeros(32), reference_only)["0.0"]["all"]
    assert downside["conservative_net_delta_per_eligible"] == pytest.approx(-(1 - cal.quotes[-1, 1]) / 32)
    shared = study.selection(cal, reference_only, reference_only)["0.0"]["all"]
    assert shared["conservative_net_delta_per_eligible"] == 0
    assert study.entry_bands(np.asarray([.20, .299, .30, .36, .45, .46, .56, .65])).tolist() == [
        "20-29", "20-29", "30-35", "36-45", "36-45", "46-55", "56-65", "56-65"
    ]


@pytest.mark.parametrize("reserved", [1795513500, 1796688000, 1797033600, 1797379200, 1797638400, 1797984000])
def test_registered_windows_cannot_be_reused(reserved):
    future = 1900000800
    valid = {"fit": (future, future+900), "calibration": (future+900, future+1800),
             "prospective": (future+1800, future+2700)}
    study.guard_cohort(Registry("unused", valid, 0))
    with pytest.raises(ValueError, match="reserved"):
        study.guard_cohort(Registry("unused", {**valid, "fit": (reserved, reserved+900)}, 0))
    with pytest.raises(ValueError, match="prospective"):
        study.dataset({}, None, "prospective", {}, "", 5)


def test_label_latency_must_bind_to_the_registered_reaction_delay():
    opened = 1900000800
    decision = opened + 90
    payload = {
        "schema": "master-v1-export.v1", "phase": "fit", "registry_sha256": "pin", "head": study.HEAD,
        "rows": [{"ticker": "KXBTC15M-X", "side": "UP", "opens_at": opened, "decision_at": decision,
                  "ask": .40, "bid": .38, "bid_size": 4, "ask_size": 4, "quote_at": decision - 1,
                  "quote_event_at": decision - 2, "engines": {"A": {"value": .5, "version": "a", "received_at": decision - 1}},
                  "label": {"value": -.01, "kind": "verified_executable_net",
                            "target_at": decision + 120, "known_at": decision + 130}}],
    }
    plan = Registry("pin", {"fit": (opened, opened + 900)}, opened - 900)
    fit, _ = study.dataset(payload, plan, "fit", {"A": "a"}, study.EXCHANGE_QUOTE_CLOCK, 5)
    assert fit.net.tolist() == [-.01]
    with pytest.raises(ValueError, match="reaction delay"):
        study.dataset(payload, plan, "fit", {"A": "a"}, study.EXCHANGE_QUOTE_CLOCK, 10)
