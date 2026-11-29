import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import research_order_flow_value as research


START = datetime(2026, 11, 19, tzinfo=timezone.utc)


def test_matched_forward_comparison_purges_labels_not_yet_received():
    rows = [{"sample_id": str(i), "decision_at": START + timedelta(minutes=i),
             "label_at": START + timedelta(minutes=i + 2), "y": i % 2, "baseline": .5,
             "features": {"price.a": i % 3, "flow.b": i % 2}} for i in range(25)]
    rows[-1]["features"].pop("flow.b")
    predictions, counts = research.walk_forward(rows, {
        "eval_start": rows[22]["decision_at"], "eval_end": START + timedelta(hours=1),
        "min_train": 20, "l2": 10, "candidates": {"price_only": ["price.a"], "flow": ["price.a", "flow.b"]},
    })
    assert counts["evaluation_records"] == 3 and counts["matched_feature_records"] == 2
    assert [row["train_n"] for row in predictions] == [20, 21]
    assert all(set(row["p"]) == {"price_only", "flow"} for row in predictions)


def test_loader_rejects_protected_decisions_and_late_features(tmp_path):
    path = tmp_path / "research.jsonl"
    row = {"sample_id": "x", "target": "opening_final", "decision_at": START.isoformat(),
           "label_observed_at": (START + timedelta(minutes=15)).isoformat(),
           "baseline_generated_at": START.isoformat(), "baseline_probability": .5,
           "label": "UP", "families": {"flow": {
               "received_at": (START + timedelta(seconds=1)).isoformat(), "values": {"cvd": 0.1}}}}
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="received after"):
        research.load_records(path, {"target": "opening_final"})
    row["decision_at"] = research.DEVELOPMENT_END.isoformat()
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="documented development period"):
        research.load_records(path, {"target": "opening_final"})


@pytest.mark.parametrize("target", list(research.TARGETS))
def test_competition_scores_recorded_calls_and_separates_each_target(tmp_path, target):
    first, last, label_delay, source = research.TARGETS[target]
    export, spec = tmp_path / "development.jsonl", tmp_path / "comparison.json"
    records = []
    for i in range(24):
        opened = START + timedelta(minutes=15 * i)
        decision = opened + timedelta(seconds=last)
        records.append({
            "sample_id": str(i), "market_id": f"ticker-{i}", "target": target,
            "opens_at": opened.isoformat(), "decision_at": decision.isoformat(),
            "label_observed_at": (opened + timedelta(seconds=label_delay + 1)).isoformat(),
            "label_origin": source, "label": i % 2, "baseline_probability": .95,
            "baseline_generated_at": (opened + timedelta(seconds=first)).isoformat(),
            "baseline_model_version": "version-a", "baseline_call": "WAIT",
            "families": {family: {"received_at": decision.isoformat(), "event_at": decision.isoformat(),
                                  "quality": "VERIFIED", "values": {"v": i % 2}}
                         for family in ("price", "walls", "trades")},
        })
        records[-1]["families"]["trades"].update(
            continuous_coverage=True, coverage_through_at=decision.isoformat(),
            coverage_started_at=(decision - timedelta(seconds=300)).isoformat())
        if target == "first6":
            minute6 = opened + timedelta(minutes=6)
            records[-1]["btc_reference"] = {
                "source": "Fixture BTC/USD close",
                "open": {"reference_at": opened.isoformat(), "received_at": opened.isoformat(), "price": 100},
                "minute6": {"reference_at": minute6.isoformat(), "received_at": minute6.isoformat(),
                            "price": 101 if i % 2 else 99},
            }
    records[-1]["families"]["trades"]["continuous_coverage"] = False
    spec.write_text(json.dumps({
        "target": target, "competition": True, "threshold": .55, "min_train": 20, "l2": 10,
        "eval_start": records[21]["decision_at"], "eval_end": (START + timedelta(hours=7)).isoformat(),
        "flow_max_age_s": 2, "trade_lookback_s": 300,
        "candidates": {"price_only": ["price.v"], "price_walls": ["price.v", "walls.v"],
                                           "price_walls_trades": ["price.v", "walls.v", "trades.v"]},
    }))
    export.write_text("\n".join(map(json.dumps, records)))
    report = research.evaluate(export, spec)
    assert report["target"] == target and report["scoreboard_schema"] == "order-flow-competition-v1"
    assert report["approaches"]["recorded_baseline"]["wait"] == 2
    assert report["approaches"]["price_walls"]["missing_from_evaluation"] == 1
    assert report["approaches"]["combined_research"]["versions"] == ["equal-weight-abc-v1"]
    assert report["approaches"]["combined_research"]["n"] == report["approaches"]["price_only"]["n"]
    assert "trades_increment" in report["comparisons"]
    assert set(report["comparisons_to_recorded_baseline"]) == {
        "price_only", "price_walls", "price_walls_trades", "combined_research"}
    assert (report["comparisons"]["price_walls"]["vs_recorded_baseline_ci95"]
            == report["comparisons_to_recorded_baseline"]["price_walls"]["paired_bootstrap_ci95"])
    if target == "first6":
        records[0]["label"] = 1
        export.write_text("\n".join(map(json.dumps, records)))
        with pytest.raises(ValueError, match="disagrees with the BTC reference"):
            research.evaluate(export, spec)
        records[0]["label"] = 0
    records[-1]["decision_at"] = (datetime.fromisoformat(records[-1]["decision_at"]) + timedelta(seconds=1)).isoformat()
    export.write_text("\n".join(map(json.dumps, records)))
    with pytest.raises(ValueError, match="decision outside target cutoff"):
        research.evaluate(export, spec)
    forward_spec = json.loads(spec.read_text()) | {
        "prospective_start": "2026-11-28T00:00:00Z", "eval_start": "2026-11-29T00:00:00Z",
        "eval_end": "2026-11-30T00:00:00Z",
    }
    spec.write_text(json.dumps(forward_spec))
    with pytest.raises(ValueError, match="cannot consume prospective holdout"):
        research.evaluate(export, spec)


def test_calibration_bins_do_not_drop_decimal_boundary_probabilities():
    metrics = research._metrics([.3, .6, .7, .8, .9, 1], [0, 1, 1, 0, 1, 1], .55)
    assert sum(row["n"] for row in metrics["calibration_bins"]) == 6


def test_discrimination_is_separate_from_directional_calls():
    constant = research._metrics([.453, .453, .453, .453], [1, 0, 1, 0], .55)
    assert constant["auc"] == .5 and constant["wait"] == 4
    narrow_but_ordered = research._metrics([.454, .452, .455, .451], [1, 0, 1, 0], .55)
    assert narrow_but_ordered["auc"] == 1 and narrow_but_ordered["accuracy"] is None


def test_nested_candidate_uses_distinct_purged_blocks_and_responds_to_input():
    rows = [{"sample_id": str(i), "decision_at": START + timedelta(minutes=15 * i),
             "label_at": START + timedelta(minutes=15 * i + 7), "y": i % 2, "baseline": .5,
             "features": {"price.a": 2 * (i % 2) - 1}} for i in range(81)]
    # This label was not observable when inner tuning started.
    rows[3]["label_at"] = rows[48]["decision_at"]
    blocks = research._nested_blocks(rows[:-1])
    fit, tune, calibration = blocks
    assert rows[3] not in fit
    assert max(r["label_at"] for r in fit) < min(r["decision_at"] for r in tune)
    assert max(r["label_at"] for r in tune) < min(r["decision_at"] for r in calibration)
    spec = {"eval_start": rows[-1]["decision_at"], "eval_end": rows[-1]["decision_at"] + timedelta(seconds=1),
            "min_train": 60, "l2": 10, "candidates": {"price_only": ["price.a"]}, "nested_l2_grid": [.1, 10]}
    predictions, _ = research.walk_forward(rows, spec)
    opposite = [*rows[:-1], {**rows[-1], "features": {"price.a": 1}, "y": 1}]
    higher, _ = research.walk_forward(opposite, spec)
    assert predictions[0]["nested_penalty"] == higher[0]["nested_penalty"] == {"price_only": .1}
    assert predictions[0]["p"]["price_only_nested_calibrated"] < .45
    assert higher[0]["p"]["price_only_nested_calibrated"] > .55
    changed_labels = [*rows[:-1], {**rows[-1], "y": 1}]
    repeated, _ = research.walk_forward(changed_labels, spec)
    assert repeated[0]["p"] == predictions[0]["p"]


def test_fresh_capture_requires_disjoint_market_inventories_before_parsing_labels(tmp_path):
    spec_path, records = tmp_path / "spec.json", tmp_path / "export.jsonl"
    spec = {"target": "first6", "competition": True, "threshold": .55, "min_train": 60, "l2": 10,
            "eval_start": "2026-12-06T00:00:00Z", "eval_end": "2026-12-07T00:00:00Z",
            "flow_max_age_s": 2, "trade_lookback_s": 300,
            "candidates": {"price_only": ["price.v"], "price_walls": ["price.v", "walls.v"],
                           "price_walls_trades": ["price.v", "walls.v", "trades.v"]},
            "isolated_capture": {"registered_at": "2026-12-03T00:00:00Z", "starts_at": "2026-12-05T00:00:00Z",
                                 "protected_market_ids": {name: ["KX-" + name] for name in research.PROTECTED_PROGRAMS},
                                 "protected_openings": {name: ["2026-12-05T01:00:00Z"]
                                                        for name in research.PROTECTED_PROGRAMS}}}
    spec_path.write_text(json.dumps(spec))
    loaded = research._load_spec(spec_path)
    records.write_text(json.dumps({"sample_id": "one", "target": "first6", "market_id": " kx-of2 ",
                                   "decision_at": "2026-12-05T01:00:00Z"}))
    with pytest.raises(ValueError, match="belongs to a protected evaluation"):
        research.load_records(records, loaded)
    records.write_text(json.dumps({"sample_id": "one", "target": "first6", "market_id": "different-format",
                                   "decision_at": "2026-12-05T01:00:00Z",
                                   "opens_at": "2026-12-04T18:00:00-07:00"}))
    with pytest.raises(ValueError, match="opening belongs to a protected evaluation"):
        research.load_records(records, loaded)
    spec["isolated_capture"]["protected_market_ids"].pop("OF2")
    spec_path.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match="protected market inventories"):
        research._load_spec(spec_path)
