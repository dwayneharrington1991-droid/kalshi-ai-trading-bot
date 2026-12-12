"""Engine E adapter: the real frozen SCALP2-P file, scoring equal to the service's own tp_predict, and a real
dev-bundle market with the subset of features derivable from the bundle (partial coverage)."""
import math
import pytest
import research_road90_engine_e as E
import research_road90_engine_interface as I
import research_road90_topbook_train as T
from research_road90_local_resources import requires_dev_bundle


@pytest.fixture(scope="module")
def model():
    return E.load_model()


def test_digest_is_the_services_pinned_digest(model):
    import hashlib
    assert hashlib.sha256(E.MODEL.read_bytes()).hexdigest() == E.MODEL_SHA256
    assert set(model["models"].keys()) == set(E.HORIZONS)


def test_matches_the_services_tp_predict_when_the_service_is_importable(model):
    svc = pytest.importorskip("smart_scalp_service")
    names = model["models"]["120"]["features"]
    feats = {n: (0.1 * (i % 3) if i % 4 else None) for i, n in enumerate(names)}
    assert math.isclose(E.predict(model, "120", feats), svc.tp_predict(model["models"]["120"], [feats.get(n) for n in names]),
                        rel_tol=1e-12)


def test_missing_all_features_abstains(model):
    out = E.emit(model, "120", {}, "KXBTC15M-TEST", "yes", decision_t=1000.0, emitted_at=1000.1,
                 newest_input_t=999.9)
    assert out.abstain and out.abstain_reason == "all_features_missing"


def test_tampered_model_is_refused(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"models": {}}', encoding="utf-8")
    with pytest.raises(I.InterfaceError, match="does not match the pinned service digest"):
        E.load_model(p)


@requires_dev_bundle
def test_real_market_partial_coverage_validates(model):
    series = T.series_by_market(T.B.BUNDLE)
    ticker, states = next((k, v) for k, v in series.items() if len(v) > 400)
    t = states[-1][0]
    mids = [(lv[0, 0] + lv[0, 2]) / 2 for _, lv in states]
    ask = states[-1][1][0, 2]
    spread = states[-1][1][0, 2] - states[-1][1][0, 0]
    def ret(sec):
        return mids[-1] - mids[-1 - sec] if len(mids) > sec else None
    feats = {"ask": ask, "spread": spread, "elapsed": None, "secs_left": None,
             "ret15": ret(15), "ret30": ret(30), "ret60": ret(60), "ret120": ret(120), "ask_chg5": ret(5)}
    out = E.emit(model, "120", feats, ticker, "yes", decision_t=t, emitted_at=t + 0.1, newest_input_t=t)
    assert out.abstain is False
    assert 0.0 <= out.probability <= 1.0
    assert out.engine_id == "E" and out.horizon_s == 120
