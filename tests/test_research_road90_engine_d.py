"""Engine D adapter on a REAL dev-bundle Kalshi mid series with the cached Chronos-Bolt tiny weights (uncalibrated)."""
import pytest
import research_road90_engine_d as D
import research_road90_engine_interface as I
import research_road90_topbook_train as T
from research_road90_local_resources import requires_hf_cache


@pytest.fixture(scope="module")
def pipe():
    return D.load_pipeline()


@pytest.fixture(scope="module")
def real_mids():
    series = T.series_by_market(T.B.BUNDLE)
    for ticker, states in series.items():
        if len(states) > D.CONTEXT_S + 60:
            mids = [(lv[0, 0] + lv[0, 2]) / 2 for _, lv in states]
            times = [t for t, _ in states]
            return ticker, mids, times
    pytest.skip("no market with enough real history")


@requires_hf_cache
def test_weights_digest_matches_cached_file():
    import hashlib
    snap = next((D.CACHE / "snapshots").iterdir())
    assert D.weights_digest() == hashlib.sha256((snap / "model.safetensors").read_bytes()).hexdigest()


@requires_hf_cache
def test_real_series_emits_a_valid_uncalibrated_probability(pipe, real_mids):
    ticker, mids, times = real_mids
    t = times[-1]
    out = D.emit(pipe, mids, ticker, "yes", decision_t=t, emitted_at=t + 0.2,
                 newest_mid_t=t, digest=D.weights_digest())
    assert out.abstain is False
    assert 0.05 <= out.probability <= 0.95
    assert out.engine_id == "D" and "uncalibrated" in out.engine_version
    assert out.input_receipts == {"kalshi_mid": t}


@requires_hf_cache
def test_forecast_is_deterministic_on_the_same_real_context(pipe, real_mids):
    ticker, mids, times = real_mids
    p1 = D.prob_up(pipe, mids)
    p2 = D.prob_up(pipe, mids)
    assert p1 == p2


@requires_hf_cache
def test_short_context_abstains(pipe):
    out = D.emit(pipe, [0.5] * 10, "KXBTC15M-TEST", "yes", decision_t=100.0, emitted_at=100.1,
                 newest_mid_t=100.0, digest=D.weights_digest())
    assert out.abstain and out.abstain_reason == "insufficient_context" and out.probability is None
