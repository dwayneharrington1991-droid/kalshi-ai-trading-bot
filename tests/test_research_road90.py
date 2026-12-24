from pathlib import Path
import sys
import time

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90 as study  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def quote(t, bid=.31, ask=.32, age=0):
    return {"t": t, "ub": bid, "ua": ask, "ubs": 10, "uas": 10, "quote_age": age}


def labels(rows, entry, *, horizon=210, delay=5):
    return study.label_paths(rows, [r["t"] for r in rows], "UP", 90, horizon, delay, .32, entry, 1., .31)


@pytest.mark.parametrize("horizon", study.HORIZONS)
@pytest.mark.parametrize("delay", study.DELAYS)
def test_future_bid_requires_independent_quote_at_manual_arrival(horizon, delay):
    at = 90 + horizon + delay
    rows = [quote(at - 1, .75, .76), quote(at, .67, .68, age=1), quote(at + 1, .44, .46)]
    result, status, deadline, exits = labels(rows, None, horizon=horizon, delay=delay)
    assert result == {"bid": .44, "rise": 1}
    assert status == "entry_unobserved" and deadline == at + 5 and not exits
    known, status, _, exits = labels(rows, (90 + delay, .33), horizon=horizon, delay=delay)
    assert status == "missed" and known["profit"] == known["net"] == 0
    assert set(exits.values()) == {0}


def test_target_requires_executable_delayed_sale_and_incomplete_path_censors_profit():
    rows = [quote(t) for t in range(95, 311)]
    rows[100 - 95] = quote(100, .50, .51)
    rows[105 - 95] = quote(105, .49, .50)
    result, status, _, _ = labels(rows, (95, .32))
    assert status == "observed" and result["target_hit"] == result["profit"] == 1
    assert result["time_to_target"] == 15
    with_gap = [r for r in rows if not 120 <= r["t"] <= 140]
    unresolved, status, _, exits = labels(with_gap, (95, .32))
    assert status == "path_unobserved"
    assert "net" not in unresolved and "profit" not in unresolved and not exits


def test_engine_snapshots_reject_duplicates_and_exclude_late_or_wrong_version():
    when = 1800000000
    plan = Registry("hash", {"fit": (when, when + 900)}, when)
    row = {"ticker": "KXBTC15M-A", "opens_at": when, "decision_at": when + 90, "side": "UP", "engines": {
        "A": {"event_at": when + 87, "received_at": when + 89, "version": "a", "value": .6},
        "B": {"event_at": when + 89, "received_at": when + 91, "version": "b", "value": .7},
        "C": {"event_at": when + 89, "received_at": when + 90, "version": "other", "value": .8}}}
    packet = {"schema": "road90-engine-outputs.v1", "phase": "fit", "registry_sha256": "hash", "rows": [row]}
    assert list(study.index_engines(packet, plan, "fit", {"A": "a", "B": "b", "C": "c"}).values()) == [{"A": .6}]
    packet["rows"].append(row)
    with pytest.raises(ValueError, match="duplicate"):
        study.index_engines(packet, plan, "fit", {"A": "a"})


def sample(i, group):
    opened = (i + 1) * 900
    scores = (i % 7) / 10
    return {"ticker": f"{group}{i}", "open": opened, "decision": opened + 90, "known": opened + 440, "side": "UP",
            "bid": .32, "ask": .34, "spread": .02, "age": .1, "momentum": .01, "engines": {"A": scores},
            "labels": {"bid": .18 + scores, "profit": int(scores > .3), "net": scores - .3},
            "status": "observed", "risk_bound": .36, "exit_net": {"fixed_target": .01}}


def test_stacking_folds_purge_whole_market_and_assessment_labels_cannot_change_forecasts(monkeypatch):
    monkeypatch.setattr(study, "MIN_MARKETS", 5)
    fit = [sample(i, "fit") for i in range(40)]
    assessment = [sample(i, "assessment") for i in range(42, 48)]
    original = study.base
    calls = []

    def causal(train, assess, head, names):
        calls.append(len(assess))
        assert max(r["open"] + 900 for r in train) < min(r["open"] for r in assess)
        assert {r["ticker"] for r in train}.isdisjoint(r["ticker"] for r in assess)
        return original(train, assess, head, names)

    monkeypatch.setattr(study, "base", causal)
    first = study.train_forecasts(fit, assessment, "bid", ("A",))
    assert len(calls) == 4 and "master_oof" in first
    for row in assessment:
        row["labels"]["bid"] = .01
    second = study.train_forecasts(fit, assessment, "bid", ("A",))
    np.testing.assert_allclose(first["master_oof"], second["master_oof"])
    checked = study.evaluate(fit, assessment, ("A", "B"))
    assert checked["matched_rows"] == 0 and checked["single_engine_matched"]["A"]["heads"]["bid"]
    assert not checked["single_engine_matched"]["B"]["heads"]
    assert checked["quote_heads"]["bid"]["persistence"]["rows"] == 6


def test_selectivity_counts_unknowns_and_large_exit_loss_separately():
    rows = [sample(i, "a") for i in range(3)]
    rows[0]["labels"].clear()
    rows[1]["labels"]["net"] = -.20
    rows[2]["labels"]["net"] = .50
    for row, baseline, candidate in zip(rows, (None, -.20, .40), (None, -.05, -.03)):
        row["exit_net"] = {"fixed_target": baseline, "target_with_stop": candidate}
    summary = study.policies(rows, {"net": {"m": np.full(3, .10)}, "profit": {"m": np.full(3, .8)}})
    cell = summary["m"]["30-35/0.8/0.03"]
    assert cell["eligible"] == 3 and cell["pnl_unresolved"] == cell["known_losses_at_least_10c"] == 1
    assert cell["lower_net_per_eligible"] == pytest.approx((-.36 - .20 + .50) / 3)
    exit_rule = study.compare_exits(rows)["30-35"]["target_with_stop"]
    assert exit_rule["matched_known"] == 2
    assert exit_rule["winners_sacrificed"] == exit_rule["large_losses_avoided"] == 1


def test_anchored_baseline_retains_decision_bid_and_ignores_assessment_labels():
    train = [sample(i, "f") for i in range(31)]
    for row in train:
        row["labels"]["bid"] = row["bid"] + .06
    assessment = [sample(34, "a")]
    assessment[0]["labels"]["bid"] = .02
    assert study.anchored_residual(train, assessment).tolist() == pytest.approx([.38])


@pytest.mark.parametrize("phase,registry_id", [("fit", "other"), ("calibration", "right")])
def test_quotes_need_phase_and_registry_binding_even_when_digest_matches(phase, registry_id, monkeypatch, tmp_path):
    plan = Registry("right", {"fit": (0, 900)}, 0)
    monkeypatch.setattr(study, "pinned_json", lambda *args: {"phase": phase, "registry_sha256": registry_id})
    monkeypatch.setattr(study, "market_stream", lambda *args: pytest.fail("opened mismatched quote tape"))
    with pytest.raises(ValueError, match="registry or phase mismatch"):
        study.phase_quotes(tmp_path, "pin", plan, "fit")


def test_cli_checks_protected_overlap_before_opening_data(monkeypatch, capsys):
    now = time.time()
    monkeypatch.setattr(study, "registry", lambda *args: Registry("pinned", {"fit": (1797033600, 1797034500)}, now))
    monkeypatch.setattr(study, "pinned_json", lambda path, digest: pytest.fail("opened study packet before exclusion"))
    monkeypatch.setattr(sys, "argv", ["road90", "--registry", "plan.json", "--registry-sha256", "pin", "--fit", "fit",
                                      "--fit-sha256", "pin", "--calibration", "assessment", "--calibration-sha256", "pin"])
    with pytest.raises(SystemExit) as err:
        study.main()
    assert err.value.code == 2 and "overlaps a reserved cohort" in capsys.readouterr().err


def test_larger_targets_use_actual_after_fee_delayed_bid_and_time():
    rows = [quote(t) for t in range(95, 311)]
    rows[100 - 95] = quote(100, .55, .56)
    rows[105 - 95] = quote(105, .48, .49)
    result, _, _, _ = labels(rows, (95, .32))
    assert result["target_hit_5c"] == result["target_hit_10c"] == 1
    assert result["target_hit_15c"] == result["target_hit_20c"] == 0
    assert result["time_to_target_5c"] == 15
    assert "time_to_target_20c" not in result
    assert result["max_adverse_net"] == pytest.approx(-.05)


def test_large_target_censors_missing_exit_receipt_even_on_continuous_path():
    rows = [quote(t) for t in range(95, 306)]
    rows[294 - 95] = quote(294, .51, .52)
    rows = [r for r in rows if r["t"] not in (299, 300)]
    result, _, _, _ = labels(rows, (95, .32))
    assert "target_hit_15c" not in result


def test_proxy_uses_causal_covered_samples_and_rejects_reference_gaps():
    times = list(range(30, 92))
    rows = [{"ref_age": 0, "ref": 100 + index / 20, "strike": 100} for index in times]
    features = study.proxy_reference(rows, times, 90, "UP")
    assert features is not None and features[2] > 0 and features[1] < features[0]
    rows[-1]["ref"] = 999999
    assert study.proxy_reference(rows, times, 90, "UP") == features
    assert study.proxy_reference(rows, times, 90, "DOWN")[0] == -features[0]
    for t in range(45, 52):
        rows[t - 30]["ref_age"] = -1
    assert study.proxy_reference(rows, times, 90, "UP") is None


def test_matched_random_baseline_preserves_selection_count_within_market():
    records = [{"ticker": "a", "lower": .1}, {"ticker": "a", "lower": -.3},
               {"ticker": "b", "lower": -.6}, {"ticker": "c", "lower": .9}]
    result = study.matched_random(records, [True, True, True, False], [True, False, False, True])
    assert result["selected"] == result["markets"] == 1
    assert result["expected_net_per_selected"] == pytest.approx(-.1)


def test_anchor_head_corrects_for_all_planned_horizon_delay_cells():
    rows = [sample(i, "a") for i in range(6)]
    for row in rows:
        row["labels"]["bid"] = .50
    results = study.scores(rows, "bid", {"persistence": np.full(6, .32), "quote_ridge": np.full(6, .4),
                                        "anchored_quote_residual": np.full(6, .48)})
    sign = results["anchored_quote_residual"]["persistence_market_sign_test"]
    assert sign == {"better": 6, "worse": 0, "ties": 0, "p_adjusted_20_cells": .625}


def test_large_target_keeps_70_cent_cap_off_the_sell_side_and_counts_after_fees():
    rows = [quote(t, .34, .35) for t in range(95, 311)]
    rows[100 - 95] = quote(100, .80, .81)
    rows[105 - 95] = quote(105, .76, .77)
    output, _, _, _ = study.label_paths(rows, [r["t"] for r in rows], "UP", 90, 210, 5, .35,
                                       (95, .33), 1., .34)
    assert study.gross_target(.35, 40) == .75
    assert study.gross_target(.45, 40) == .85
    assert study.gross_target(.65, 40) is None
    assert output["gross_hit_40c"] == 1 and output["gross_time_40c"] == 15
    assert output["gross_net_40c"] == pytest.approx(.39)
    assert output["max_favorable_net"] == pytest.approx(.43)
    assert output["bid"] == .34


def test_large_target_after_competing_stop_is_not_credited():
    rows = [quote(t, .31, .32) for t in range(95, 311)]
    rows[110 - 95] = quote(110, .18, .19)
    rows[115 - 95] = quote(115, .16, .17)
    rows[160 - 95] = quote(160, .78, .79)
    result, _, _, _ = labels(rows, (95, .32))
    assert result["gross_hit_40c"] == 0
    assert result["gross_net_40c"] == pytest.approx(-.19)
    assert result["max_favorable_net"] > .40


def test_target_choice_uses_prior_only_and_missing_calibration_penalty(monkeypatch):
    monkeypatch.setattr(study, "MIN_MARKETS", 5)
    fit = [sample(i, "fit") for i in range(60)]
    assess = [sample(i, "assess") for i in range(61, 67)]
    for r in fit + assess:
        r["labels"]["gross_net_40c"] = .15
        r["labels"]["gross_hit_40c"] = int((r["open"] // 900) % 2 == 0)

    def model(train, rows, head, names):
        assert max(r["open"] + 900 for r in train) < min(r["open"] for r in rows)
        if head == "gross_hit_40c":
            return {"quote_logistic": np.asarray([.80 if (r["open"] // 900) % 2 == 0 else .2 for r in rows])}
        if head == "gross_net_40c":
            return {"quote_ridge": np.full(len(rows), .12)}
        return {}

    monkeypatch.setattr(study, "train_forecasts", model)
    clean = study.plan_targets(fit, assess, ())
    assert clean["selected_targets"] == {40: 3}
    assert clean["matched_fixed_targets"][40]["observed_pairs"] == 3
    assert clean["matched_fixed_targets"][5]["unresolved_pairs"] == 3
    for row in assess:
        row["labels"]["gross_hit_40c"] = 0
        row["labels"]["gross_net_40c"] = -.25
    changed = study.plan_targets(fit, assess, ())
    assert changed["selected_targets"] == clean["selected_targets"]
    assert changed["performance"]["all"]["average_loss"] == pytest.approx(-.25)
    for row in fit[-5:]:
        row["labels"].pop("gross_net_40c")
    penalized = study.plan_targets(fit, assess, ())
    assert penalized["net_margin"] > .40 and not penalized["selected_targets"]


def test_named_paths_keep_exact_decision_ask_and_apply_market_grid_correction():
    rows = [dict(sample(i, "r"), ask=.35 if i < 6 else .3505) for i in range(8)]
    for row in rows:
        row["labels"].update(gross_net_40c=.03, gross_hit_40c=1)
    rows[0]["status"] = "exit_unobserved"  # The +3¢ policy lost its quote, unlike this target.
    table = study.named_target_paths(rows)
    assert table["35c_to_75c"]["selected"] == 6
    assert table["35c_to_75c"]["lower_net_per_call"] == pytest.approx(.03)
    assert table["35c_to_75c"]["entry_counts"] == {"filled": 6}
    assert table["35c_to_75c"]["verified_target_hit_rate"] == 1.
    grid = study.target_economics(rows, dict.fromkeys(range(8), 40), fixed_grid=True)
    assert grid["30-35"]["net_market_sign_test"]["planned_cells"] == 800
    assert grid["30-35"]["net_market_sign_test"]["adjusted_p"] == 1.


def test_diverse_master_keeps_quote_drops_redundant_and_weak_oof_arms():
    y = np.asarray([.05, .15, .25, .35, .45, .55])
    error = np.asarray([.02, -.02, .01, -.01, .03, -.03])
    predictors = np.column_stack((y + .10, y + error, y + 2 * error, y + .30, y + error[::-1] ** 2))
    assert set(study.diverse_engines(predictors, y, list("ABCDEF"), False)) == {0, 1, 4}
