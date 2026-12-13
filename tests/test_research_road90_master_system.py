from dataclasses import asdict, replace

import pytest

import research_road90_engine_interface as EI
import research_road90_master_system as master


OUTCOME = "contract-bid-rises/v1"
HORIZON = 180
PRODUCERS = (
    master.Producer("deep-lob", "C", "deep/1", "a" * 64),
    master.Producer("gated-gru", "C", "gru/1", "b" * 64),
    master.Producer("chronos", "D", "chronos/1", "c" * 64),
)


def frame(t, market="market", values=(0.84, 0.79, 0.81), *, regime="fast"):
    key = master.DecisionKey(market, "yes", OUTCOME, HORIZON, t)
    entries = tuple(master.Signal(OUTCOME, EI.make(
        engine_id=p.engine_id, engine_version=p.engine_version, model_digest=p.model_digest,
        market_ticker=market, side="yes", decision_t=t, emitted_at=t + .01, input_receipts={"book": t - .5},
        horizon_s=HORIZON, probability=value,
    )) for p, value in zip(PRODUCERS, values))
    return master.Frame(key, t + .04, entries, regime, t - 1 if regime else None)


def phase(prefix, start, n=40):
    rows = []
    for i in range(n):
        outcome = i % 2
        values = (0.84, 0.79, 0.81) if outcome else (0.16, 0.21, 0.19)
        decision = frame(start + i * 20, f"{prefix}{i}", values, regime="fast" if i % 4 < 2 else "calm")
        rows.append(master.Label(decision, outcome, decision.key.decision_t + HORIZON, .5,
                                 decision.key.decision_t - 1))
    return rows


@pytest.fixture(scope="module")
def model():
    return master.fit(phase("fit", 1000), phase("cal", 3000), PRODUCERS, outcome=OUTCOME, horizon_s=HORIZON)


def test_fit_freeze_predict_and_score_independent_markets(model, tmp_path):
    artifact = tmp_path / "master.json"
    digest = master.save(model, artifact)
    assert master.load(artifact, digest) == model
    with pytest.raises(FileExistsError):
        master.save(model, artifact)
    assert master.save(model, tmp_path / "copy.json") == digest
    with pytest.raises(ValueError, match="digest"):
        master.load(artifact, "0" * 64)
    forecast = master.predict(model, frame(6000))
    assert .5 < forecast.probability < 1
    assert set(forecast.probabilities) == {"deep-lob", "gated-gru", "chronos"}
    assert set(forecast.attribution) == set(forecast.input_sha256) == set(forecast.probabilities)
    assert forecast.uncertainty_range[0] <= forecast.probability <= forecast.uncertainty_range[1]
    result = master.evaluate(model, phase("assessment", 7000, n=12))
    assert result["coverage"] == 1 and result["score"]["correct"] == 12
    assert result["score"]["scored"] == result["paired"]["markets"] == 12
    assert result["score"]["calibration_error"] < .25
    assert result["paired"]["master_brier"] < result["paired"]["reference_brier"]
    assert set(result["scores_by_regime"]) == {"calm", "fast"}
    assert result["engine_ablation"]["chronos"]["markets"] == 12


def test_frozen_fit_is_independent_of_row_and_producer_order(model):
    second = master.fit(reversed(phase("fit", 1000)), reversed(phase("cal", 3000)), reversed(PRODUCERS),
                        outcome=OUTCOME, horizon_s=HORIZON)
    assert second.digest() == model.digest()


def test_phase_rejects_reused_markets_early_labels_and_leaking_baselines():
    fit = phase("fit", 1000)
    for rows, explanation in (
            (phase("fit", 3000), "overlap"),
            (phase("cal", 2200), "embargo"),
            ([replace(fit[0], known_at=fit[0].frame.key.decision_t), *fit[1:]], "horizon"),
            ([replace(fit[0], baseline_received_at=fit[0].frame.key.decision_t + 1), *fit[1:]], "baseline"),
    ):
        inputs = (rows, phase("cal", 3000)) if explanation in ("horizon", "baseline") else (fit, rows)
        with pytest.raises(ValueError, match=explanation):
            master.fit(*inputs, PRODUCERS, outcome=OUTCOME, horizon_s=HORIZON)


def test_assessment_abstentions_unresolved_and_reused_markets_are_accounted_for(model):
    rows = phase("assessment", 7000, n=4)
    rows[0] = replace(rows[0], outcome=None, known_at=None)
    rows[1] = replace(rows[1], frame=replace(rows[1].frame, emitted_at=7025))
    report = master.evaluate(model, rows)
    assert report["decisions"] == 4 and report["unresolved"] == 1 and report["score"]["scored"] == 2
    assert report["qualified"] == 3 and report["abstentions"] == {"late_emission": 1}
    with pytest.raises(ValueError, match="overlap"):
        master.evaluate(model, phase("fit", 7000, n=1))


def test_output_matching_duplicate_clock_and_model_identity_guards(model):
    data = frame(6000)
    wrong = replace(data.signals[0], outcome="different-event")
    with pytest.raises(ValueError, match="unmatched"):
        master.predict(model, replace(data, signals=(wrong, *data.signals[1:])))
    with pytest.raises(ValueError, match="duplicate"):
        master.predict(model, replace(data, signals=(data.signals[0], *data.signals)))
    late = replace(data.signals[0], output=replace(data.signals[0].output, emitted_at=6000.1))
    with pytest.raises(ValueError, match="emitted after"):
        master.predict(model, replace(data, signals=(late, *data.signals[1:])))
    wrong_version = replace(data.signals[2], output=replace(data.signals[2].output, model_digest="d" * 64))
    out = master.predict(model, replace(data, signals=(*data.signals[:2], wrong_version)))
    assert out.probability is None and out.abstain_reason == "insufficient_eligible_engine_families"
    assert "chronos" not in out.input_sha256


def test_stale_disagreement_regime_and_domain_abstain(model):
    data = frame(6000)
    stale = replace(data.signals[2], output=replace(data.signals[2].output, input_receipts={"book": 5980}))
    assert master.predict(model, replace(data, signals=(*data.signals[:2], stale))).probability is None
    assert master.predict(model, replace(data, regime_received_at=5990)).abstain_reason == "stale_regime"
    assert master.predict(model, frame(6000, values=(0.99, .99, .99))).abstain_reason == "out_of_domain"
    assert master.predict(model, frame(6000, values=(0.16, .21, .81))).abstain_reason == "engine_disagreement"
    assert master.predict(model, frame(3000)).abstain_reason == "fit_market_or_pre_freeze"


def test_regime_evidence_orthogonalizes_and_does_not_force_weak_family(model):
    assert all(set(dict(item.regime_weights)) == {"fast", "calm"} for item in model.engines)
    weights = [replace(item, regime_weights=(("fast", 0.0), ("calm", item.reliability)))
               if item.producer.engine_id == "D" else item for item in model.engines]
    selective = replace(model, engines=tuple(weights))
    assert master.predict(selective, frame(6000, regime="fast")).abstain_reason == "insufficient_eligible_engine_families"
    assert master.predict(selective, frame(6000, regime="calm")).probability is not None


def test_untrained_or_insufficient_evidence_stays_unavailable():
    model = master.fit(phase("fit", 1000, n=5), phase("cal", 3000, n=5), PRODUCERS,
                       outcome=OUTCOME, horizon_s=HORIZON)
    assert model.engines == ()
    assert master.predict(model, frame(6000)).probability is None


def test_constituent_scores_compare_only_identical_resolved_master_calls(model):
    cohort = phase("untouched", 7000, n=4)
    cohort[0] = replace(cohort[0], outcome=None, known_at=None)
    summary = master.evaluate(model, cohort)
    assert summary["unresolved"] == 1
    paired = summary["constituent_comparisons"]["chronos"]
    assert paired["available_decisions"] == 4
    assert paired["matched_raw"]["decisions"] == summary["score"]["scored"]
    assert paired["matched_calibrated"]["decisions"] == paired["matched_raw"]["decisions"]
    assert paired["matched_raw"]["block_ci95"] is None
