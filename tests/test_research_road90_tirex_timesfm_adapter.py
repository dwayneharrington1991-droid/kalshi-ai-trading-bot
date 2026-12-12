"""Portable adapter tests (dev venv, fake models). Real-model smoke runs in the isolated environment."""
import math
import pytest
import research_road90_tirex_timesfm_adapter as A


class FakeTiRex:
    def forecast(self, context, prediction_length):
        import torch
        n = prediction_length
        q = torch.zeros((1, n, 9))
        m = torch.full((1, n), 0.5)
        return q, m


class FakeTimesFM:
    def forecast(self, horizon, inputs):
        import numpy as np
        return np.full((1, horizon), 0.5), np.zeros((1, horizon, 10))


CTX = [0.5 + 0.001 * i for i in range(200)]


def test_tirex_forecast_shapes_and_fields():
    out = A.forecast_tirex(FakeTiRex(), CTX, 16)
    assert out["abstain"] is False and len(out["median"]) == 16 and len(out["quantiles"]) == 16


def test_timesfm_forecast_shapes_and_fields():
    out = A.forecast_timesfm(FakeTimesFM(), CTX, 128)
    assert out["abstain"] is False and len(out["median"]) == 128


@pytest.mark.parametrize("h", [0, 65])
def test_tirex_refuses_horizons_outside_its_verified_limit(h):
    with pytest.raises(ValueError):
        A.forecast_tirex(FakeTiRex(), CTX, h)


def test_timesfm_refuses_horizon_above_its_native_limit():
    with pytest.raises(ValueError):
        A.forecast_timesfm(FakeTimesFM(), CTX, 129)


def test_short_context_abstains_with_reason():
    out = A.forecast_tirex(FakeTiRex(), CTX[:10], 16)
    assert out["abstain"] is True and out["abstain_reason"].startswith("context_too_short")


def test_non_finite_context_abstains():
    bad = list(CTX)
    bad[5] = float("nan")
    out = A.forecast_timesfm(FakeTimesFM(), bad, 16)
    assert out["abstain"] is True and out["abstain_reason"] == "non_finite_context"


def test_unknown_model_is_refused():
    with pytest.raises(ValueError):
        A._check("chronos", CTX, 16)


class FakeChronos2:
    def predict_quantiles(self, inputs, prediction_length, quantile_levels):
        import torch
        n = prediction_length
        q = torch.zeros((1, n, len(quantile_levels)))
        m = torch.zeros((1, n))
        return q, m


def test_chronos2_accepts_longer_horizons_up_to_its_ceiling():
    out = A.forecast_chronos2(FakeChronos2(), CTX, 180)
    assert out["abstain"] is False and out["horizon"] == 180


def test_chronos2_refuses_beyond_its_ceiling():
    with pytest.raises(ValueError):
        A.forecast_chronos2(FakeChronos2(), CTX, 1025)


def test_chronos2_abstains_on_short_context():
    out = A.forecast_chronos2(FakeChronos2(), CTX[:5], 64)
    assert out["abstain"] is True


def test_timesfm_mean_column_is_not_a_quantile_level():
    import numpy as np

    class MeanOutsideRange(FakeTimesFM):
        def forecast(self, horizon, inputs):
            q = np.zeros((1, horizon, 10))
            q[0, :, 0] = 9.0                       # mean, deliberately outside the quantile ordering
            q[0, :, 1:] = np.linspace(0.1, 0.9, 9)  # quantile levels 0.1..0.9
            return np.full((1, horizon), 0.5), q

    out = A.forecast_timesfm(MeanOutsideRange(), CTX, 4)
    assert len(out["quantiles"][0]) == 9
    assert out["quantiles"][0][0] == pytest.approx(0.1) and out["quantiles"][0][-1] == pytest.approx(0.9)


def test_chronos_bolt_refuses_beyond_its_native_64_steps():
    with pytest.raises(ValueError):
        A.forecast_chronos_bolt(None, CTX, 65)


def test_chronos_bolt_abstains_on_short_context_without_calling_the_model():
    out = A.forecast_chronos_bolt(None, [0.5] * 10, 8)
    assert out["abstain"] is True and out["abstain_reason"].startswith("context_too_short")


def test_chronos_bolt_passes_a_two_dimensional_context():
    import torch

    class ShapeChecking:
        def predict_quantiles(self, ctx, prediction_length, quantile_levels):
            assert ctx.ndim == 2, "Chronos-Bolt expects (batch, time)"
            n = prediction_length
            q = torch.zeros(1, n, len(quantile_levels))
            q[0, :, :] = torch.tensor([0.4, 0.5, 0.6])
            return q, None

    out = A.forecast_chronos_bolt(ShapeChecking(), CTX, 8)
    assert out["abstain"] is False and len(out["median"]) == 8
