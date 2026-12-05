import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_shadow_artifact as shadow
from scalp_research_forecast import prepare_market
from train_scalp_shadow_artifact import fit_bundle


def test_portable_hazard_matches_trained_calibrated_forecast():
    pytest.importorskip("sklearn")

    def group(prefix):
        return [{"ticker": f"{prefix}-{i}", "event": i % 3, "seconds": 90 if i % 3 else 300,
                 "base": [.4, .41, .8, 1, 1, 1, i % 2 / 10, 0]} for i in range(12)]

    predict, meta = shadow.hz.fit_hazard(group("train"), group("cal"), "base", "logistic", portable=True)
    restored = shadow.target_predictor({**meta, "features": "base"})
    assert restored(group("test")) == pytest.approx(predict(group("test")), abs=1e-12)


def test_portable_bid_quantile_matches_offline_fit():
    width = 2 * len(shadow.contract.INPUTS)
    rng = np.random.default_rng(13)
    inputs = rng.random((40, width))
    prices = .40 + inputs[:, 0] * .08
    predict, params = shadow.contract.fit_quantile(inputs, prices, .5, epochs=5, portable=True)
    restored = shadow.bid_predictor(params)
    assert restored(inputs[:5]) == pytest.approx(predict(inputs[:5]), abs=1e-12)


def test_shadow_loader_pins_bytes_and_separates_fresh_engine_observations(tmp_path):
    payload = {"schema": shadow.SCHEMA, "feature_schema": shadow.FEATURE_SCHEMA,
               "cohort_end": shadow.contract.TEST_END, "mode": "shadow_only", "bundle_sha256": "0" * 64,
               "delay": 5, "required_features": [], "bids": {}, "targets": {
                   "3": {"features": "base", "temperature": 1.,
                         "affine": {"weights": [[0.] * 9] * 3, "offset": [0., 0., 0.]}}}}
    path = tmp_path / "shadow.json"
    raw = json.dumps(payload).encode()
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="pinned digest"):
        shadow.load_artifact(path, "1" * 64)
    loaded = shadow.load_artifact(path, hashlib.sha256(raw).hexdigest())
    opened = shadow.contract.epoch(shadow.contract.TEST_END)
    now = opened + 31
    market, times = prepare_market({"ticker": "TEST", "opens_at": shadow.contract.TEST_END, "fee_multiplier": 1,
                                    "rows": [{"t": 30, "quote_age": 0, "ub": .40, "ua": .41, "ubs": 1, "uas": 1}]})
    obs = {"ticker": "TEST", "engine": "A", "kind": "bid_rise", "side": "UP", "calibrated": True,
           "probability": .6, "receipt_epoch": now, "asof_epoch": now, "horizon_seconds": 120, "model_sha256": "f" * 64}
    pins = {("A", "bid_rise"): "f" * 64, ("H", "settle_up"): "f" * 64, ("E", "target_hit"): "f" * 64}
    fresh = loaded.score(market, times, "UP", now, {}, {}, [obs,
                        dict(obs, asof_epoch=now + 1), dict(obs, calibrated=False),
                        dict(obs, engine="H", kind="settle_up", side=None, horizon_seconds=None),
                        dict(obs, engine="E", kind="target_hit", objective_net_cents=3)], engine_pins=pins)
    assert fresh["mode"] == "shadow_only" and fresh["status"] == "RESEARCH_ONLY"
    assert [row["engine"] for row in fresh["engine_observations"]["bid_rise"]] == ["A"]
    assert [row["engine"] for row in fresh["engine_observations"]["settle_up"]] == ["H"]
    assert [row["engine"] for row in fresh["engine_observations"]["target_hit"]] == ["E"]
    assert not loaded.score(market, times, "UP", now, {}, {}, [obs])["engine_observations"]["bid_rise"]
    stale = loaded.score(market, times, "UP", now + 6, {}, {}, [obs], engine_pins=pins)
    assert stale["status"] == "UNAVAILABLE" and not stale["engine_observations"]["bid_rise"]
    with pytest.raises(ValueError, match="evaluation cutoff"):
        loaded.score(market, times, "UP", opened - 1, {}, {})


def test_trainer_refuses_unverified_bundle(tmp_path):
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="private handoff"):
        fit_bundle(tmp_path, "1" * 64, 5, "base", [], False)


def test_portable_anchored_model_scores_from_kalshi_quotes_without_external_feeds():
    models = {q: shadow.bid_predictor({"kind": "anchored_change", "fallback": 0., "buckets": {"2|0": offset}})
              for q, offset in ((.1, -.10), (.5, .01), (.9, .12))}
    start = shadow.contract.TEST_END
    market, times = prepare_market({"ticker": "TEST", "opens_at": start, "fee_multiplier": 1,
                                    "rows": [{"t": 30, "quote_age": 0, "ub": .40, "ua": .41, "ubs": 1, "uas": 1}]})
    artifact = shadow.ShadowArtifact("a" * 64, "b" * 64, 5, ("decision_bid", "decision_ask"), {}, {120: models})
    score = artifact.score(market, times, "UP", shadow.COHORT_END_EPOCH + 31, {}, {})
    assert score["status"] == "RESEARCH_ONLY"
    assert score["future_bid_quantiles"][120] == pytest.approx({.1: .30, .5: .41, .9: .52})
    assert score["targets"] == []
