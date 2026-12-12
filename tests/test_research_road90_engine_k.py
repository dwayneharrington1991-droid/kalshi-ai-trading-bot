"""Engine K adapter: fit equals the module's fit on the same data; digest freezing; abstention. Synthetic data only."""
import json
import math
import random
from pathlib import Path

import pytest
import research_flip_k2 as M
import research_road90_engine_k as K
import research_road90_engine_interface as I


def _data(n=300, seed=4):
    rnd = random.Random(seed)
    X, y = [], []
    for _ in range(n):
        a, b_, c, d = rnd.gauss(0, 1), rnd.gauss(0, 1), rnd.uniform(0, 1), rnd.gauss(0, 0.3)
        p = 1 / (1 + math.exp(-(1.2 * a - 0.8 * b_ + 0.5 * d)))
        X.append([a, b_, c, d])
        y.append(1 if rnd.random() < p else 0)
    return X, y


def test_fit_matches_the_research_module_exactly():
    X, y = _data()
    params = K.fit_params(X, y)
    module_predict = M.fit(X, y)
    for row in X[:25]:
        assert math.isclose(K.predict(params, row), module_predict(row), rel_tol=1e-12, abs_tol=1e-15)


def test_frozen_file_round_trips_and_refuses_tampering(tmp_path):
    X, y = _data()
    params = K.fit_params(X, y)
    p = tmp_path / "k2.json"
    d = K.save_frozen(params, p)
    loaded, d2 = K.load_frozen(p)
    assert d == d2 == K.digest(params)
    blob = json.loads(p.read_text(encoding="utf-8"))
    blob["params"]["b"] += 1.0
    p.write_text(json.dumps(blob), encoding="utf-8")
    with pytest.raises(I.InterfaceError, match="do not match their digest"):
        K.load_frozen(p)


def test_emitted_output_carries_the_frozen_digest_and_validates():
    X, y = _data()
    params = K.fit_params(X, y)
    d = K.digest(params)
    feats = dict(zip(K.FEATURES, X[0]))
    out = K.emit(params, d, feats, "KXBTC15M-TEST", "yes", decision_t=1000.0, emitted_at=1000.1, newest_input_t=999.9)
    assert out.abstain is False and 0.0 <= out.probability <= 1.0
    assert out.model_digest == d and out.engine_id == "K" and out.horizon_s == 120


def test_missing_flow_feature_abstains():
    X, y = _data()
    params = K.fit_params(X, y)
    feats = dict(zip(K.FEATURES, X[0]))
    feats["flow_toward_trailing_30s"] = None
    out = K.emit(params, K.digest(params), feats, "KXBTC15M-TEST", "yes", decision_t=1000.0, emitted_at=1000.1,
                 newest_input_t=999.9)
    assert out.abstain and out.abstain_reason == "missing_feature"
