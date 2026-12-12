import pytest
import research_road90_forecast_clock as clock


def samples(cadence):
    return [(i * cadence, .40) for i in range(64)]


@pytest.mark.parametrize("name,step", [("chronos_bolt", 5), ("tirex", 5), ("chronos2", 1), ("timesfm", 5)])
def test_elapsed_horizon_uses_only_supported_native_steps(name, step):
    result = clock.prepare(name, samples(step), 63 * step, 300, step)
    assert result["status"] == "READY" and result["steps"] == 300 // step


def test_bolt_cannot_extrapolate_and_clock_refuses_inconsistent_data():
    assert clock.prepare("chronos_bolt", samples(1), 63, 180, 1)["status"] == "UNSUPPORTED_NATIVE_HORIZON"
    points = samples(1)
    points[30] = (30.2, .40)
    assert clock.prepare("chronos2", points, 63, 180, 1)["status"] == "GAP_OR_INCONSISTENT_CADENCE"
    points[-1] = (63.4, .55)
    assert clock.prepare("chronos2", points, 63, 180, 1)["status"] == "INVALID_OR_FUTURE_INPUT"


def test_fresh_but_shifted_context_cannot_move_the_scoring_clock():
    assert clock.prepare("chronos2", samples(1), 64, 180, 1)["status"] == "DECISION_NOT_ALIGNED"
