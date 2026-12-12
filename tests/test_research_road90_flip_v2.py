"""FLIP V2 target contract (90207): targets are absent without a validated model; never manufactured."""
import research_road90_flip_v2 as V2


class Unvalidated:
    model_id = "candidate_x"
    validated = False
    def predict_target(self, ctx, h):
        return 80.0


class Validated:
    model_id = "validated_y"
    validated = True
    def __init__(self, out):
        self.out = out
    def predict_target(self, ctx, h):
        return self.out


def test_no_model_means_absent_target():
    f = V2.forecast_target(None, 5.0, [], 15)
    assert f.present is False and f.predicted_target_c is None


def test_unvalidated_model_never_produces_a_target():
    assert V2.forecast_target(Unvalidated(), 5.0, [], 15).present is False


def test_validated_target_is_kept_within_the_executable_range_and_must_exceed_entry():
    assert V2.forecast_target(Validated(46.0), 5.0, [], 15).predicted_target_c == 46.0
    assert V2.forecast_target(Validated(99.99), 5.0, [], 15).predicted_target_c == 99.99
    assert not V2.forecast_target(Validated(250.0), 5.0, [], 15).present
    assert not V2.forecast_target(Validated(100.0), 5.0, [], 15).present
    assert V2.forecast_target(Validated(3.0), 5.0, [], 15).present is False
    assert V2.forecast_target(Validated(float("nan")), 5.0, [], 15).present is False


def test_infinite_or_non_numeric_target_cannot_be_made_executable():
    for value in (float("inf"), float("-inf"), True, "46"):
        assert not V2.forecast_target(Validated(value), .1, [], 15).present


def test_rounding_cannot_create_a_non_appreciating_target():
    assert not V2.forecast_target(Validated(.5001), .5, [], 15).present
