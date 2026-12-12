"""Tests for command 90145 anticipatory detection across horizons. Synthetic samples only."""
import pytest
import research_road90_anticipation as A


def _s(ask_now, ask_then, depth=20.0):
    return {"times": [85.0, 100.0], "ask": [ask_then, ask_now], "depth": [depth, depth]}


@pytest.mark.parametrize("h", A.HORIZONS)
def test_every_required_horizon_is_accepted(h):
    r = A.detect_horizon(_s(0.40, 0.30), t=100.0, close_t=100.0 + h / 2, horizon_s=h, side="UP")
    assert r["horizon_s"] == h and r["fired"] is True


@pytest.mark.parametrize("h", [1, 90, 200])
def test_unlisted_horizons_are_refused(h):
    with pytest.raises(ValueError):
        A.detect_horizon(_s(0.4, 0.3), t=100.0, close_t=110.0, horizon_s=h, side="UP")


def test_outside_horizon_does_not_fire():
    r = A.detect_horizon(_s(0.40, 0.30), t=100.0, close_t=100.0 + 200.0, horizon_s=60, side="UP")
    assert r["fired"] is False


def test_flat_move_does_not_fire_at_any_horizon():
    for h in A.HORIZONS:
        r = A.detect_horizon(_s(0.40, 0.385), t=100.0, close_t=105.0, horizon_s=h, side="UP")
        assert r["fired"] is False


def test_thin_depth_does_not_fire():
    r = A.detect_horizon(_s(0.40, 0.30, depth=5.0), t=100.0, close_t=105.0, horizon_s=30, side="UP")
    assert r["fired"] is False


def test_class_split_is_anticipated_below_half_and_confirmed_at_or_above():
    below = A.detect_horizon(_s(0.45, 0.30), t=100.0, close_t=105.0, horizon_s=30, side="UP")
    above = A.detect_horizon(_s(0.55, 0.40), t=100.0, close_t=105.0, horizon_s=30, side="UP")
    assert below["class"] == "anticipated" and above["class"] == "confirmed"
    assert below["split_status"] == "PROPOSED, NOT CONFIRMED"


def test_registry_restored_after_call():
    import research_road90_reversal_detector as RD
    before = RD.ALLOWED_WINDOWS
    A.detect_horizon(_s(0.4, 0.3), t=100.0, close_t=105.0, horizon_s=30, side="UP")
    assert RD.ALLOWED_WINDOWS == before
