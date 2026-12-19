"""Tests for the developing-reversal detector. Synthetic decision-time samples only."""
import research_road90_reversal_detector as D

CLOSE = 1000.0


def _samples(asks, depths, times=None):
    times = times or [CLOSE - 300 + i for i in range(len(asks))]
    return {"times": times, "ask": asks, "depth": depths}


def _rising(start, end, depth=50):
    """one sample per second for 300 s ending at CLOSE-1, ask rising linearly from start to end over the last 15 s"""
    n = 300
    asks = [start] * (n - 15) + [start + (end - start) * (i + 1) / 15 for i in range(15)]
    return _samples(asks, [depth] * n)


def test_rising_ask_in_final_60s_fires_for_up():
    s = _rising(0.40, 0.45)
    r = D.detect(s, t=CLOSE - 1, close_t=CLOSE, window_s=60, side="UP")
    assert r["fired"], r["reasons"]


def test_low_price_alone_never_triggers_flat_book_at_four_cents():
    flat = _samples([0.04] * 300, [50.0] * 300)
    r = D.detect(flat, t=CLOSE - 1, close_t=CLOSE, window_s=60, side="UP")
    assert r["fired"] is False and any("move" in x for x in r["reasons"])


def test_low_price_with_a_real_move_still_needs_the_absolute_move():
    tiny = _rising(0.02, 0.025)          # low price, move only 0.005: below the absolute 0.02 floor
    r = D.detect(tiny, t=CLOSE - 1, close_t=CLOSE, window_s=60, side="UP")
    assert any("move" in x for x in r["reasons"])
    assert r["fired"] is False


def test_outside_window_does_not_fire():
    s = _rising(0.40, 0.45)
    r = D.detect(s, t=CLOSE - 200, close_t=CLOSE, window_s=120, side="UP")
    assert r["fired"] is False and any("outside window" in x for x in r["reasons"])


def test_thin_depth_does_not_fire():
    asks = [0.40] * 285 + [0.41 + 0.005 * i for i in range(15)]
    s = _samples(asks, [3.0] * 300)
    r = D.detect(s, t=CLOSE - 1, close_t=CLOSE, window_s=60, side="UP")
    assert r["fired"] is False and any("depth" in x for x in r["reasons"])


def test_down_side_uses_its_own_ask_with_the_same_rule():
    s = _rising(0.35, 0.40)
    r = D.detect(s, t=CLOSE - 1, close_t=CLOSE, window_s=120, side="DOWN")
    assert r["fired"] and r["side"] == "DOWN"


def test_no_history_never_fires():
    s = _samples([0.4], [50.0], times=[CLOSE - 1.0])
    r = D.detect(s, t=CLOSE - 30, close_t=CLOSE, window_s=60, side="UP")
    assert r["fired"] is False and "no decision-time history" in r["reasons"]


def test_invalid_window_and_side_are_refused():
    s = _rising(0.40, 0.45)
    import pytest
    with pytest.raises(ValueError):
        D.detect(s, t=CLOSE - 30, close_t=CLOSE, window_s=90, side="UP")
    with pytest.raises(ValueError):
        D.detect(s, t=CLOSE - 30, close_t=CLOSE, window_s=60, side="YES")


def test_threshold_does_not_fire_when_rebound_quote_is_stale():
    samples = _samples([.30, .40], [50., 50.], times=[970., 984.])
    result = D.detect(samples, t=995., close_t=1000., window_s=60, side="UP")
    assert not result["fired"]
    assert any("stale" in reason for reason in result["reasons"])
