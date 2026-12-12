"""Engine J pipeline software tests on synthetic series. Not evidence of predictive skill."""
import os
import hashlib
import numpy as np
import research_road90_engine_j_pipeline as J
import research_road90_onset_model as OM


def _series():
    ext_t = [float(i) for i in range(200)]
    ext_p = [60000.0 * (1.0 + 0.001 * np.sin(i / 9.0)) for i in range(200)]
    kal_t = [float(i) for i in range(200)]
    kal_mid = [0.40 + 0.0002 * i for i in range(200)]
    return ext_t, ext_p, kal_t, kal_mid


def test_features_use_only_past_samples():
    ext_t, ext_p, kal_t, kal_mid = _series()
    f1 = J.build_features(ext_t, ext_p, kal_t, kal_mid, 120.0)
    p2 = list(ext_p)
    p2[121:] = [1.0] * (len(p2) - 121)
    assert J.build_features(ext_t, p2, kal_t, kal_mid, 120.0) == f1


def test_unfitted_engine_abstains():
    ext_t, ext_p, kal_t, kal_mid = _series()
    out = J.EngineJ().emit("KXBTC15M-TEST", 120.0, ext_t, ext_p, kal_t, kal_mid)
    out.validate()
    assert out.abstain is True and out.abstain_reason == "model_not_fitted"


def test_short_history_abstains_with_reason():
    ext_t, ext_p, kal_t, kal_mid = _series()
    rng = np.random.default_rng(5)
    m = OM.OnsetModel(epochs=10).fit(rng.normal(size=(40, 2)), (rng.uniform(size=40) > 0.5).astype(float))
    out = J.EngineJ(m).emit("KXBTC15M-TEST", 20.0, ext_t, ext_p, kal_t, kal_mid)
    assert out.abstain is True and out.abstain_reason == "incomplete_features"


def test_fitted_engine_emits_a_valid_probability():
    ext_t, ext_p, kal_t, kal_mid = _series()
    rng = np.random.default_rng(6)
    m = OM.OnsetModel(epochs=30).fit(rng.normal(size=(100, 2)), (rng.uniform(size=100) > 0.5).astype(float))
    out = J.EngineJ(m).emit("KXBTC15M-TEST", 120.0, ext_t, ext_p, kal_t, kal_mid)
    out.validate()
    assert out.abstain is False and 0.0 <= out.probability <= 1.0


def test_frozen_study_document_is_present_and_hashed():
    repo = os.path.join(os.path.dirname(__file__), "..")
    path = os.path.join(repo, J.STUDY_DOC)
    assert os.path.exists(path)
    assert len(hashlib.sha256(open(path, "rb").read()).hexdigest()) == 64
