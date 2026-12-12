"""Engine F pipeline software tests on synthetic series. Not evidence of predictive skill."""
import math
import numpy as np
import pytest
import research_road90_engine_f_pipeline as F
import research_road90_engine_interface as EI
import research_road90_onset_model as OM


def _series(n=400):
    times = [float(i) for i in range(n)]
    prices = [100.0 * math.exp(0.0005 * math.sin(i / 7.0)) for i in range(n)]
    return times, prices


def test_unfitted_engine_abstains_with_reason():
    times, prices = _series()
    out = F.EngineF().emit("KXBTC15M-TEST", 350.0, times, prices)
    out.validate()
    assert out.abstain is True and out.abstain_reason == "model_not_fitted" and out.probability is None


def test_short_history_abstains_with_incomplete_features():
    times, prices = _series(20)
    rng = np.random.default_rng(0)
    m = OM.OnsetModel(epochs=20).fit(rng.normal(size=(50, 5)), (rng.uniform(size=50) > 0.5).astype(float))
    out = F.EngineF(m).emit("KXBTC15M-TEST", 15.0, times, prices)
    assert out.abstain is True and out.abstain_reason == "incomplete_features"


def test_fitted_engine_emits_a_valid_probability_with_model_digest():
    times, prices = _series()
    rng = np.random.default_rng(1)
    X = rng.normal(size=(200, 5))
    y = (rng.uniform(size=200) > 0.5).astype(float)
    m = OM.OnsetModel(epochs=50).fit(X, y)
    out = F.EngineF(m).emit("KXBTC15M-TEST", 350.0, times, prices)
    out.validate()
    assert out.abstain is False and 0.0 <= out.probability <= 1.0
    assert out.model_digest == m.digest() and len(out.model_digest) == 64


def test_features_are_causal():
    times, prices = _series()
    f1 = F.build_features(times, prices, 350.0)
    shifted = list(prices)
    shifted[360:] = [1.0] * (len(shifted) - 360)
    assert F.build_features(times, shifted, 350.0) == f1


def test_output_never_leaks_future_inputs_into_receipts():
    times, prices = _series()
    m = OM.OnsetModel(epochs=5).fit(np.random.default_rng(2).normal(size=(60, 5)), np.zeros(60))
    out = F.EngineF(m).emit("KXBTC15M-TEST", 350.0, times, prices)
    with pytest.raises(EI.InterfaceError):
        EI.make(engine_id="F", engine_version="x", model_digest=None, market_ticker="T", side="yes",
                decision_t=10.0, emitted_at=10.0, input_receipts={"late": 11.0}, abstain=True, abstain_reason="x")
