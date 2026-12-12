"""Software tests for the inference component: decision-time only, all architectures load. Synthetic states."""
import numpy as np
import pytest
import research_road90_inference as I
import research_road90_tensor as tz


def _states(n=400, t0=1000.0, bid=0.40):
    lv, _ = tz.levels_from_book({bid: 10.0}, {0.60: 10.0})
    return [(t0 + k * 0.5, lv) for k in range(n)]


@pytest.mark.parametrize("name", I.ARCHITECTURES)
def test_every_architecture_loads_and_returns_a_probability(name):
    mu = np.zeros((tz.CHANNELS,), np.float32); sd = np.ones((tz.CHANNELS,), np.float32)
    p = I.Predictor(name, mu, sd)
    prob, audit = p.predict(_states(), decision_t=1150.0)
    assert audit["reason"] == "ok"
    assert 0.0 <= prob <= 1.0


@pytest.mark.parametrize("name", I.ARCHITECTURES)
def test_no_lookahead_future_states_do_not_change_the_prediction(name):
    mu = np.zeros((tz.CHANNELS,), np.float32); sd = np.ones((tz.CHANNELS,), np.float32)
    p = I.Predictor(name, mu, sd)
    past = _states(n=300)  # up to t = 1149.5
    base, _ = p.predict(past, decision_t=1150.0)
    future = past + [(1150.5 + k * 0.5, tz.levels_from_book({0.99: 5.0}, {0.01: 5.0})[0]) for k in range(200)]
    after, _ = p.predict(future, decision_t=1150.0)
    assert base == after


def test_stale_inputs_return_none_with_reason():
    mu = np.zeros((tz.CHANNELS,), np.float32); sd = np.ones((tz.CHANNELS,), np.float32)
    p = I.Predictor("causal_tcn", mu, sd)
    prob, audit = p.predict(_states(n=10), decision_t=5000.0)
    assert prob is None and audit["reason"] == "no_fresh_state"


def test_unknown_architecture_is_refused():
    with pytest.raises(ValueError):
        I.Predictor("not_a_model", np.zeros(5), np.ones(5))
