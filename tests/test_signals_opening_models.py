"""Opening model identity, display neutrality, immutable as-of features and learning."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import math

import pytest

from src.signals_display import prediction_engine as engine
from src.signals_display.monitor import Journal
from tests.test_signals_display import NOW
from tests.test_signals_prediction_engine import history, market, points


def opening(**kwargs):
    return engine.opening_forecast(
        market(),
        history(NOW - timedelta(minutes=1), NOW - timedelta(seconds=1)),
        points(),
        NOW + timedelta(seconds=2),
        **kwargs,
    )


@pytest.mark.parametrize("p", [0.5, 0.5000000000000507, 0.4999999999, 0.50049, 0.49951])
def test_display_ties_are_neutral_without_changing_raw_probabilities(p):
    assert engine.direction_label(p) == "NEUTRAL"
    assert engine.display_probability_pair(p) == {
        "up": 50.0,
        "down": 50.0,
        "precision_percentage_points": 0.1,
    }
    old = {"model": "opening24h-zero-drift-final-average-v1", "up": p, "direction": "DOWN"}
    before = deepcopy(old)
    audit = engine.opening_diagnostics(old)
    assert audit["display_direction"] == "NEUTRAL" and audit["raw_probability_up"] == p
    assert old == before


def test_real_direction_and_complementary_rounding_remain_visible():
    assert engine.direction_label(0.47805) == "DOWN"
    assert engine.display_probability_pair(0.47805)["up"] == 47.8
    assert engine.direction_label(0.50051) == "UP"
    assert engine.direction_label(None) == "UNCLEAR"
    assert engine.display_probability_pair(float("nan"))["up"] is None


def test_opening_diagnostics_exposes_wait_probability_policy_and_asof_times():
    saved = {
        "model": "opening-candidate/test-model", "up": 0.61, "direction": "WAIT",
        "opens_at": "2026-11-16T12:00:00+00:00",
        "generated_at": "2026-11-16T12:00:01+00:00",
        "data_cutoff": "2026-11-16T12:00:00+00:00",
        "confidence": {"status": "EXPERIMENTAL CALIBRATED CANDIDATE"},
        "decision_policy": {"threshold": 0.65, "otherwise": "WAIT"},
        "model_selection": {
            "status": "EXPERIMENTAL_OPENING_CANDIDATE",
            "opening_ensemble_active": True,
            "loaded_at": "2026-11-16T11:00:00+00:00",
            "available_at": "2026-11-16T10:00:00+00:00",
            "labels_available_through": "2026-11-15T00:00:00+00:00",
        },
    }
    audit = engine.opening_diagnostics(saved)
    assert audit["raw_probability_up"] == 0.61
    assert audit["display_direction"] == "WAIT"
    assert audit["directional_threshold"] == 0.65
    assert audit["model_selection_status"] == "EXPERIMENTAL_OPENING_CANDIDATE"
    assert audit["model_loaded_at"] < audit["opening_timestamp"]
    assert audit["input_data_cutoff"] == audit["opening_timestamp"]


def test_opening_fallback_explains_model_and_feature_role_not_constant_probability():
    result = opening(
        audit_context={
            "official_contracts": 80,
            "minimum_contracts": 170,
            "artifact_status": "No trained artifact",
        }
    )
    audit = engine.opening_diagnostics(result, {"learning_status": {"active": "ensemble"}})
    assert audit["model_id"] == "opening24h-zero-drift-final-average-v1"
    assert not audit["opening_ensemble_active"] and audit["live_ensemble_active"]
    assert "80/170" in audit["promotion_blocker"]
    assert not audit["constant_probability"]
    assert result["probability_inputs"]["hard_coded_probability"] is False
    assert audit["history_available_before_open"] and audit["frozen_feature_count"] > 15
    assert result["up"] == pytest.approx(
        0.5 * (1 + math.erf(result["probability_inputs"]["z_score"] / math.sqrt(2)))
    )
    assert result["direction"] == "UNCLEAR"
    assert result["confidence"]["status"] == "NO VERIFIED EDGE"
    assert result["opening_quality_guard"]["status"] == "WAIT_UNCALIBRATED_FALLBACK"
    assert engine.recorded_opening_direction(result) == "UNCLEAR"


def test_unvalidated_fallback_wait_does_not_hide_legacy_directional_results():
    current = opening()
    assert current["direction"] == "UNCLEAR"
    # Historical rows without an explicit saved WAIT retain their original
    # probability-derived scoring.  This prevents the new policy from erasing
    # or reclassifying prior losses.
    legacy = {
        "model": "opening24h-zero-drift-final-average-v1",
        "up": 0.7,
        "direction": "UP",
    }
    assert engine.recorded_opening_direction(legacy) == "UP"


def test_frozen_features_exclude_future_reference_and_microstructure_context():
    valid = opening()
    future = engine.opening_forecast(
        market(),
        history(NOW - timedelta(minutes=1), NOW - timedelta(seconds=1)),
        points() + [(NOW + timedelta(milliseconds=1), 999999)],
        NOW + timedelta(seconds=20),
        frozen_context={
            "cutoff": (NOW + timedelta(milliseconds=1)).isoformat(),
            "candidate_features": {"micro_5s_velocity_dollars_per_second": 999999},
        },
    )
    assert future["up"] == valid["up"]
    assert future["frozen_features"]["values"] == valid["frozen_features"]["values"]
    assert (
        future["frozen_features"]["optional_context_status"]
        == "POST_OPENING_OR_UNVERIFIABLE_CONTEXT_EXCLUDED"
    )
    assert future["frozen_features"]["max_input_received_at"] <= NOW.isoformat()


def test_multi_hour_candlestick_features_are_frozen_from_closed_history_only():
    data = history(NOW - timedelta(minutes=1), NOW - timedelta(seconds=1))
    result = engine.opening_forecast(market(), data, points(), NOW + timedelta(seconds=2))
    values = result["frozen_features"]["values"]
    for window in ("15m", "30m", "1h", "2h", "4h", "6h", "12h", "24h"):
        prefix = f"opening_{window}_"
        assert values[prefix + "return"] is not None
        assert values[prefix + "body_fraction"] is not None
        assert values[prefix + "wick_asymmetry"] is not None
        assert values[prefix + "realized_volatility"] is not None
        assert values[prefix + "relative_volume"] is not None
        assert values[prefix + "momentum_acceleration"] is not None
        assert values[prefix + "structure_strength"] is not None
        assert values[prefix + "compression_ratio"] is not None
        assert values[prefix + "breakout_state"] in {-1.0, -0.5, 0.0, 0.5, 1.0}
    assert -1 <= values["opening_multitimeframe_alignment"] <= 1
    assert 0 <= values["opening_multitimeframe_conflict_rate"] <= 1
    assert values["opening_short_long_return_divergence"] is not None
    changed = deepcopy(data)
    changed["candles"].append(
        {
            "start": int(NOW.timestamp()),
            "open": 1,
            "high": 1_000_000,
            "low": 1,
            "close": 1_000_000,
            "volume": 1_000_000,
        }
    )
    future = engine.opening_forecast(market(), changed, points(), NOW + timedelta(seconds=2))
    assert future["frozen_features"]["values"] == values


def test_asof_microstructure_is_recorded_as_candidate_not_probability_boost():
    baseline = opening()
    result = opening(
        frozen_context={
            "cutoff": NOW.isoformat(),
            "primary_source": "Coinbase BTC/USD stream",
            "candidate_features": {"micro_5s_velocity_dollars_per_second": 2.0},
            "sources": {
                "Coinbase BTC/USD stream": {
                    "windows": {
                        "5s": {
                            "status": "READY",
                            "last_received_at": (NOW - timedelta(milliseconds=500)).isoformat(),
                        }
                    }
                },
                "Kraken BTC/USD stream": {
                    "status": "LIVE",
                    "windows": {
                        "5s": {
                            "status": "READY",
                            "features": {"depth_imbalance": 0.5},
                            "last_received_at": (NOW - timedelta(milliseconds=500)).isoformat(),
                        }
                    },
                },
                "Kraken futures stream": {
                    "status": "LIVE",
                    "latest_price": 100010,
                    "data_age_seconds": 0.8,
                },
            },
        }
    )
    assert result["up"] == baseline["up"]
    f = result["frozen_features"]
    assert f["values"]["micro_5s_velocity_dollars_per_second"] == 2.0
    assert f["values"]["spot_depth_imbalance"] == 0.5
    assert f["values"]["derivatives_basis"] is not None
    assert f["max_input_received_at"] == (NOW - timedelta(milliseconds=500)).isoformat()


def test_new_opening_features_remain_immutable_after_restart(tmp_path):
    journal = Journal(tmp_path / "j.db")
    first = opening()
    saved = journal.opening_record(
        first["ticker"], "PUBLIC MARKET DATA", first, NOW + timedelta(seconds=2)
    )
    changed = deepcopy(first)
    changed["frozen_features"]["values"]["return_1m"] = 1000
    changed["up"] = 0.9
    assert (
        journal.opening_record(
            first["ticker"], "PUBLIC MARKET DATA", changed, NOW + timedelta(seconds=3)
        )
        == saved
    )
    assert Journal(tmp_path / "j.db").opening_record(first["ticker"], "PUBLIC MARKET DATA") == saved


def test_opening_dataset_uses_only_frozen_feature_records_and_official_outcomes(tmp_path):
    from src.signals_display import opening_models

    journal = Journal(tmp_path / "j.db")
    original = opening()
    journal.opening_record(
        original["ticker"], "PUBLIC MARKET DATA", original, NOW + timedelta(seconds=2)
    )
    journal.settle(
        original["ticker"], "yes", "PUBLIC MARKET DATA", (NOW + timedelta(minutes=16)).isoformat()
    )
    with journal.read() as db:
        rows = opening_models.dataset(db, NOW + timedelta(minutes=17))
        coverage = opening_models.dataset_coverage(db, NOW + timedelta(minutes=17))
    assert len(rows) == 1 and rows[0]["features"] == {
        name: value
        for name, value in original["frozen_features"]["values"].items()
        if value is not None
    }
    assert rows[0]["market"] is None and rows[0]["timestamp"] == original["generated_at"]
    assert coverage["newest_eligible_contract"] == original["ticker"]
    assert coverage["recent_official_eligibility"][-1]["status"] == "ELIGIBLE"
    candidate, report = opening_models.evaluate(rows)
    assert candidate is None and report["status"] == "INSUFFICIENT_OPENING_LABELS"
    assert not report["active_model_changed"] and not report["promotion_allowed"]
    with journal.connect() as db:
        for index, mutate in enumerate(("future", "missing")):
            clone = deepcopy(original)
            clone["ticker"] = f"KXBTC15M-{index}"
            if mutate == "future":
                clone["frozen_features"]["max_input_received_at"] = (
                    NOW + timedelta(seconds=1)
                ).isoformat()
            else:
                clone.pop("frozen_features")
            db.execute(
                "INSERT INTO btc_engine_opening VALUES (?,?,?,?,?,?,?,?)",
                (
                    "PUBLIC MARKET DATA",
                    clone["ticker"],
                    clone["generated_at"],
                    clone["data_cutoff"],
                    clone["closes_at"],
                    clone["up"],
                    clone["status"],
                    json.dumps(clone),
                ),
            )
            db.execute(
                "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
                (clone["ticker"], "official", (NOW + timedelta(minutes=16)).isoformat(), 1),
            )
    with journal.read() as db:
        assert len(opening_models.dataset(db, NOW + timedelta(minutes=17))) == 1
        coverage = opening_models.dataset_coverage(db, NOW + timedelta(minutes=17))
    assert coverage["official_settled_contracts"] == 3
    assert coverage["eligible_frozen_openings"] == 1
    assert coverage["exclusion_reasons"] == {
        "INVALID_OR_INCOMPLETE_FROZEN_PAYLOAD": 1,
        "POST_OPENING_INPUT_DETECTED": 1,
    }
    assert coverage["safe_historical_repairs_applied"] == 0
    assert "backfilled from later observations" in coverage["repair_policy"]


def test_opening_coverage_accounts_for_settlement_without_frozen_opening(tmp_path):
    from src.signals_display import opening_models

    journal = Journal(tmp_path / "j.db")
    with journal.connect() as db:
        db.execute(
            "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
            ("KXBTC15M-MISSED", "official", NOW.isoformat(), 0),
        )
    with journal.read() as db:
        coverage = opening_models.dataset_coverage(db, NOW + timedelta(seconds=1))
    assert coverage["official_settled_contracts"] == 1
    assert coverage["eligible_frozen_openings"] == 0
    assert coverage["exclusion_reasons"] == {"NO_FROZEN_OPENING_RECORD": 1}
    assert coverage["remaining_to_first_shadow_evaluation"] == 170


def test_opening_coverage_preserves_legacy_metrics_for_late_and_concurrent_rows(tmp_path):
    from src.signals_display import opening_models

    journal = Journal(tmp_path / "j.db")
    saved = opening()
    journal.opening_record(
        saved["ticker"], "PUBLIC MARKET DATA", saved, NOW + timedelta(seconds=2)
    )
    journal.settle(
        saved["ticker"],
        "yes",
        "PUBLIC MARKET DATA",
        (NOW + timedelta(minutes=16)).isoformat(),
    )
    with journal.connect() as db:
        db.execute(
            "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
            (
                "KXBTC15M-FUTURE-LABEL",
                "official",
                (NOW + timedelta(minutes=18)).isoformat(),
                0,
            ),
        )

    asof = NOW + timedelta(minutes=17)
    with journal.read() as db:
        before = opening_models.dataset_coverage(db, asof)
        assert before["official_settled_contracts"] == 1
        assert before["eligible_frozen_openings"] == 1
        assert before["newest_eligible_contract"] == saved["ticker"]

    def read_coverage():
        with journal.read() as db:
            return opening_models.dataset_coverage(db, asof)

    with ThreadPoolExecutor(max_workers=5) as pool:
        readers = [pool.submit(read_coverage) for _ in range(4)]
        with journal.connect() as db:
            db.execute(
                "INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
                (
                    "KXBTC15M-NEW-LABEL",
                    "official",
                    (NOW + timedelta(minutes=16, seconds=30)).isoformat(),
                    1,
                ),
            )
        concurrent = [future.result(timeout=10) for future in readers]

    assert all(
        result["official_settled_contracts"] in {1, 2}
        and result["eligible_frozen_openings"] == 1
        for result in concurrent
    )
    with journal.read() as db:
        after = opening_models.dataset_coverage(db, asof)
        rows = list(opening_models._opening_rows(db, asof))
        counts = {}
        eligible = []
        recent = []
        for raw in rows:
            row, reason = opening_models._assess_opening(raw, asof)
            counts[reason] = counts.get(reason, 0) + 1
            recent.append(
                {"ticker": raw[0], "label_available_at": raw[6], "status": reason}
            )
            if row is not None:
                eligible.append(row)
        expected = {
            "official_settled_contracts": sum(counts.values()),
            "eligible_frozen_openings": len(eligible),
            "excluded_contracts": sum(counts.values()) - len(eligible),
            "exclusion_reasons": {
                key: value for key, value in sorted(counts.items()) if key != "ELIGIBLE"
            },
            "eligibility_rate": len(eligible) / sum(counts.values()),
            "safe_historical_repairs_applied": 0,
            "repair_policy": (
                "No missing opening features are backfilled from later observations. "
                "Only opening-time receipt-proven snapshots may train the opening model."
            ),
            "minimum_for_first_shadow_evaluation": opening_models.MIN_CONTRACTS,
            "remaining_to_first_shadow_evaluation": max(
                0, opening_models.MIN_CONTRACTS - len(eligible)
            ),
            "edge_status": "edge unverified",
            "recent_official_eligibility": recent[-20:],
            "newest_eligible_contract": eligible[-1]["ticker"] if eligible else None,
            "newest_eligible_label_available_at": (
                eligible[-1]["label_available_at"] if eligible else None
            ),
        }

    assert after == expected
    assert after["official_settled_contracts"] == 2
    assert after["eligible_frozen_openings"] == 1
    assert after["exclusion_reasons"] == {"NO_FROZEN_OPENING_RECORD": 1}


def synthetic_rows(n=200):
    rows = []
    for i in range(n):
        start = NOW - timedelta(days=10) + timedelta(minutes=15 * i)
        y = i % 2
        rows.append(
            dict(
                ticker=f"KXBTC15M-{i}",
                timestamp=start.isoformat(),
                opens_at=start.isoformat(),
                closes_at=(start + timedelta(minutes=15)).isoformat(),
                label_available_at=(start + timedelta(minutes=15, seconds=1)).isoformat(),
                features={"distance_scaled": (2 * y - 1) * 0.001, "return_1m": (2 * y - 1) * 0.01},
                outcome=y,
                baseline=0.5,
                market=None,
                remaining=900,
                regime="test",
            )
        )
    return rows


def test_opening_selection_is_frozen_before_untouched_test_outcomes():
    from src.signals_display import opening_models

    rows = synthetic_rows()
    _candidate, report = opening_models.evaluate(rows)
    changed = deepcopy(rows)
    for row in changed[160:]:
        row["outcome"] = 1 - row["outcome"]
    _other, future = opening_models.evaluate(changed)
    assert report["trained"] and report["split_contracts"][0] >= 100
    assert report["selected_before_test"] == future["selected_before_test"]
    assert report["validation"] == future["validation"]
    assert report["test"]["selected_candidate"] != future["test"]["selected_candidate"]
    assert not report["promotion_allowed"]
    _, blocked = opening_models.evaluate(rows, used_test_contracts=report["test_contracts"])
    assert blocked["status"] == "INSUFFICIENT_UNSEEN_FORWARD_HOLDOUT"
    assert blocked["unseen_forward_contracts"] == 0
    assert blocked["required_unseen_forward_contracts"] == 30
    assert blocked["additional_unseen_contracts_needed"] == 30

    candidate, forward = opening_models.evaluate(
        synthetic_rows(230), used_test_contracts=report["test_contracts"]
    )
    assert forward["evaluation_mode"] == "FORWARD_UNSEEN_HOLDOUT"
    # Label-availability purging removes the boundary contract from each
    # development partition; the untouched forward block remains complete.
    assert forward["split_contracts"] == [159, 39, 30]
    assert set(forward["test_contracts"]).isdisjoint(report["test_contracts"])
    assert candidate is not None


def test_gradient_boosting_is_bounded_and_shadow_only():
    from src.signals_display import opening_models
    from src.signals_display.learning import preprocess

    rows = synthetic_rows(120)
    model = opening_models.fit_boost(rows, preprocess(rows), rounds=3)
    assert len(model["stumps"]) <= 3
    p = opening_models.predict(model, rows[0]["features"], baseline_probability=0.5)
    assert 0 <= p <= 1


def eligible_candidate():
    from src.signals_display import opening_models

    candidate, report = opening_models.evaluate(synthetic_rows(), used_test_contracts=set())
    assert candidate is not None and report["status"] == "SHADOW_CANDIDATE_PASSED_STATISTICAL_GATES"
    candidate.update(
        created_at=(NOW - timedelta(seconds=3)).isoformat(),
        available_at=(NOW - timedelta(seconds=2)).isoformat(),
        runtime_loaded_at=(NOW - timedelta(seconds=1)).isoformat(),
    )
    return candidate


def test_only_opening_target_artifact_available_before_open_can_be_used():
    from src.signals_display import opening_models

    candidate = eligible_candidate()
    result = opening(candidate_artifact=candidate)
    assert result["model"] == "opening-candidate/" + candidate["model_id"]
    assert (
        result["model_selection"]["validation_status"]
        == "SHADOW_CANDIDATE_PASSED_STATISTICAL_GATES"
    )
    assert result["up"] == opening_models.predict(
        candidate["model"],
        result["frozen_features"]["values"],
        baseline_probability=result["baseline_probability_up"],
    )
    for field in ("available_at", "runtime_loaded_at"):
        late = {**candidate, field: (NOW + timedelta(seconds=1)).isoformat()}
        rejected = opening(candidate_artifact=late)
        assert rejected["model"] == "opening24h-zero-drift-final-average-v1"
        assert "OPENING_ARTIFACT_INELIGIBLE" in rejected["model_selection"]["candidate_rejection"]
        assert rejected["up"] == rejected["baseline_probability_up"]
    incompatible = {**candidate, "prediction_target": "LIVE_HORIZON"}
    assert (
        opening(candidate_artifact=incompatible)["model"]
        == "opening24h-zero-drift-final-average-v1"
    )


def test_selective_candidate_decision_is_saved_and_not_repainted():
    candidate = eligible_candidate()
    candidate["decision_policy"]["kind"] = "validation_selected_symmetric_abstention"  # legacy rule under test
    candidate["decision_policy"]["threshold"] = 0.99
    candidate["report"]["selective_signal_evaluation"]["selected_threshold"] = 0.99
    result = opening(candidate_artifact=candidate)
    assert result["direction"] == "WAIT"
    assert result["decision_policy"]["threshold"] == 0.99
    changed = {**result, "up": 0.999}
    assert engine.recorded_opening_direction(changed) == "WAIT"


def test_read_only_opening_audit_scores_immutable_official_records(tmp_path):
    from src.signals_display.opening_accuracy_audit import audit

    journal = Journal(tmp_path / "audit.db")
    result = opening()
    journal.opening_record(
        result["ticker"], "PUBLIC MARKET DATA", result, NOW + timedelta(seconds=2)
    )
    journal.settle(
        result["ticker"], "yes", "PUBLIC MARKET DATA", (NOW + timedelta(minutes=16)).isoformat()
    )
    with journal.read() as db:
        report = audit(db, NOW + timedelta(minutes=17))
    assert report["read_only"] is True
    assert report["scored_probability_records"] == 1
    assert report["duplicate_opening_tickers"] == 0
    assert report["duplicate_official_outcome_tickers"] == 0
    assert report["integrity"]["future_inputs_accepted"] == 0
    assert len(report["records"]) == 1
    forensic = report["records"][0]
    assert forensic["ticker"] == result["ticker"]
    assert forensic["model"] == "opening24h-zero-drift-final-average-v1"
    assert forensic["direction"] == "UNCLEAR"
    assert forensic["correct"] is None
    assert forensic["closed_history_bars"] == 1440
    assert forensic["preopening_inputs_verified"] is True
    assert forensic["max_input_received_at"] < forensic["opens_at"]
    assert report["by_model"][forensic["model"]]["wait"] == 1
    assert report["saved_statistical_baseline_metrics"]["samples"] == 1


def test_forensic_confidence_bands_are_fixed_before_outcomes():
    from src.signals_display.opening_accuracy_audit import _confidence_band

    assert _confidence_band(0.50) == "50%-55%"
    assert _confidence_band(0.79) == "75%-80%"
    assert _confidence_band(0.85) == "80%-90%"
    assert _confidence_band(0.95) == "90%-100%"


def test_selected_candidate_keeps_independent_baseline_for_future_training(tmp_path):
    from src.signals_display import opening_models

    journal = Journal(tmp_path / "j.db")
    result = opening(candidate_artifact=eligible_candidate())
    journal.opening_record(
        result["ticker"], "PUBLIC MARKET DATA", result, NOW + timedelta(seconds=2)
    )
    journal.settle(
        result["ticker"], "yes", "PUBLIC MARKET DATA", (NOW + timedelta(minutes=16)).isoformat()
    )
    with journal.read() as db:
        rows = opening_models.dataset(db, NOW + timedelta(minutes=17))
        score_payload = json.loads(
            db.execute("SELECT payload FROM btc_engine_predictions").fetchone()[0]
        )
    assert rows[0]["baseline"] == result["baseline_probability_up"]
    assert rows[0]["baseline"] != result["up"]
    assert score_payload["baseline_up"] == result["baseline_probability_up"]


def test_neutral_forecasts_are_not_directional_accuracy_wins():
    rows = [
        {"up": 0.5000000000000507, "outcome": 1, "score_payload": {}},
        {"up": 0.4998, "outcome": 0, "score_payload": {}},
    ]
    result = engine._evaluate_rows(rows)
    assert result["samples"] == 2 and result["directional_samples"] == 0
    assert result["unclear"] == 2 and result["correct"] == 0 and result["accuracy"] is None
    assert result["brier"] is not None and result["log_loss"] is not None
