from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_master_executable_labels as labels  # noqa: E402


def quotes(prices):
    times = list(range(95, 220, 5))
    return [{"t": t, "quote_age": 0., "ub": prices.get(t, .28), "ubs": 1, "ua": .55, "uas": 1}
            for t in times], times


CONTEXT = {"decision": 90, "opened": 9000, "side": "UP", "ask": .31}


def test_target_touch_needs_delayed_bid_and_correct_fees():
    rows, times = quotes({110: .42, 115: .29, 215: .26})
    result, status = labels.label_set(CONTEXT, rows, times, 1., (95, .31), 5)
    assert status == "observed"
    assert result["target_hit_120"]["value"] == 0
    assert result["future_bid_120"]["value"] == .26
    assert result["expected_net_120"]["value"] == pytest.approx(-.06)
    assert result["expected_net_120"]["known_at"] == 9220
    assert "conditional_time_to_target_120" not in result


def test_gap_censors_path_but_not_independently_observed_horizon():
    rows, times = quotes({215: .5})
    del rows[12]
    del times[12]
    result, status = labels.label_set(CONTEXT, rows, times, 1., (95, .31), 5)
    assert status == "path_unobserved"
    assert set(result) == {"future_bid_120"}


def test_proven_conditioned_hit_and_always_honor_entry_cap():
    rows, times = quotes({110: .42, 115: .43})
    result, _ = labels.label_set(CONTEXT, rows, times, 1., (95, .31), 5)
    assert result["target_hit_120"]["value"] == 1
    assert result["conditional_time_to_target_120"]["value"] == 25
    assert labels.label_set(CONTEXT, rows, times, 1., (95, .32), 5) == ({}, "entry_limit_missed")
    assert labels.label_set({**CONTEXT, "ask": .71}, rows, times, 1., (95, .31), 5) == ({}, "ineligible")


def test_join_preserves_missing_without_reusing_wrong_side():
    from research_sledgehammer_cohort import Registry

    plan = Registry("pin", {"fit": (0, 1)}, 0)
    meta = {"registry_sha256": "pin", "phase": "fit"}
    side = {"ticker": "KXBTC15M-TEST", "opens_at": 0, "decision_at": 90, "side": "UP"}
    feats = {"schema": "master-v1-features.v1", **meta, "rows": [{**side, "ask": .31},
                                                              {**side, "side": "DOWN", "ask": .60}]}
    replay = {"schema": "master-executable-labels.v1", **meta, "delay": 5,
              "rows": [{**side, "entry_limit": .31, "labels": {"target_hit_120": {"value": 1}}}]}
    actual = labels.join(feats, replay, plan, "fit", "target_hit_120", 5)
    assert [r["label"] for r in actual["rows"]] == [{"value": 1}, None]
    feats["rows"][0]["ask"] = .32
    with pytest.raises(ValueError, match="decision ask"):
        labels.join(feats, replay, plan, "fit", "target_hit_120", 5)
