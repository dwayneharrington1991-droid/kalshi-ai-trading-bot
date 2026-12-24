"""Engine I pipeline software tests on synthetic series. Not evidence of predictive skill."""
import numpy as np
import research_road90_engine_i_pipeline as I
import research_road90_onset_model as OM


def _series():
    ext_t = [float(i) for i in range(60)]
    ext_p = [60000.0 + 2.0 * i for i in range(60)]
    kal_t = [float(i) for i in range(60)]
    kal_mid = [0.40 + 0.0005 * i for i in range(60)]
    return ext_t, ext_p, kal_t, kal_mid


def test_features_use_only_past_samples():
    ext_t, ext_p, kal_t, kal_mid = _series()
    f1 = I.build_features(ext_t, ext_p, kal_t, kal_mid, 30.0)
    ext_p2 = list(ext_p)
    ext_p2[31:] = [1.0] * (len(ext_p2) - 31)
    assert I.build_features(ext_t, ext_p2, kal_t, kal_mid, 30.0) == f1


def test_unfitted_engine_abstains():
    ext_t, ext_p, kal_t, kal_mid = _series()
    out = I.EngineI().emit("KXBTC15M-TEST", 30.0, ext_t, ext_p, kal_t, kal_mid)
    out.validate()
    assert out.abstain is True and out.abstain_reason == "model_not_fitted"


def test_missing_history_abstains_with_reason():
    ext_t, ext_p, kal_t, kal_mid = _series()
    rng = np.random.default_rng(3)
    m = OM.OnsetModel(epochs=10).fit(rng.normal(size=(40, 5)), (rng.uniform(size=40) > 0.5).astype(float))
    out = I.EngineI(m).emit("KXBTC15M-TEST", 2.0, ext_t, ext_p, kal_t, kal_mid)
    assert out.abstain is True and out.abstain_reason == "incomplete_features"


def test_fitted_engine_emits_a_valid_probability():
    ext_t, ext_p, kal_t, kal_mid = _series()
    rng = np.random.default_rng(4)
    m = OM.OnsetModel(epochs=30).fit(rng.normal(size=(100, 4)), (rng.uniform(size=100) > 0.5).astype(float))
    out = I.EngineI(m).emit("KXBTC15M-TEST", 30.0, ext_t, ext_p, kal_t, kal_mid)
    out.validate()
    assert out.abstain is False and 0.0 <= out.probability <= 1.0
