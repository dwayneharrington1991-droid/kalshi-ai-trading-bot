"""Tests for command 90146 extreme reversals. Synthetic samples only."""
import pytest
import research_road90_extreme as X


def _s(ask_then, ask_now, depth=20.0):
    return {"times": [85.0, 100.0], "ask": [ask_then, ask_now], "depth": [depth, depth]}


def test_one_tenth_cent_on_grid_fires_when_move_and_depth_pass():
    r = X.detect_extreme(_s(0.002, 0.008), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["fired"] is True and r["price"] == 0.008


def test_price_at_the_smallest_tick_is_accepted():
    assert X.on_tick_grid(0.001) is True


def test_off_grid_extreme_price_is_refused():
    r = X.detect_extreme(_s(0.0005, 0.0085), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["fired"] is False and any("tick grid" in x for x in r["reasons"])


def test_price_above_the_band_is_not_extreme():
    r = X.detect_extreme(_s(0.09, 0.15), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["fired"] is False and "not in extreme band" in r["reasons"]


def test_thin_depth_blocks_even_a_real_move():
    r = X.detect_extreme(_s(0.002, 0.010, depth=3.0), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["fired"] is False


def test_low_price_alone_does_not_fire():
    r = X.detect_extreme(_s(0.005, 0.005), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["fired"] is False


def test_only_120_and_60_windows_are_accepted():
    with pytest.raises(ValueError):
        X.detect_extreme(_s(0.002, 0.010), t=100.0, close_t=130.0, window_s=30, side="UP")


def test_result_is_marked_as_proposed_and_not_evaluated():
    r = X.detect_extreme(_s(0.002, 0.010), t=100.0, close_t=130.0, window_s=60, side="UP")
    assert r["status"] == "PROPOSED_THRESHOLD_NOT_EVALUATED"


def test_qualified_extreme_firing_is_sent_at_once_through_emission():
    import research_road90_emission as E

    class Mock:
        def __init__(self):
            self.sent = []
        def deliver(self, rec):
            self.sent.append(rec)
            return {"status": "sent"}

    det = X.detect_extreme(_s(0.002, 0.008), t=100.0, close_t=130.0, window_s=60, side="UP")
    pipe = Mock()
    out = E.on_detection(det, {"market_ticker": "KXBTC15M-TEST", "side": "UP", "decision_t": 100.0,
                               "current_price": 0.008, "executable_size": 20.0,
                               "reversal_condition": "ask rises 0.005 in 15 s at extreme"}, pipe)
    assert out.get("status") == "sent" and len(pipe.sent) == 1
    assert pipe.sent[0]["research_only"] is True and pipe.sent[0]["order"] is False


def test_detector_up_down_maps_to_flip_yes_no_in_emission():
    import research_road90_emission as E

    class Mock:
        def __init__(self):
            self.sent = []
        def deliver(self, rec):
            self.sent.append(rec)
            return {"status": "sent"}

    for side, expect in (("UP", "YES"), ("DOWN", "NO")):
        det = X.detect_extreme(_s(0.002, 0.008), t=100.0, close_t=130.0, window_s=60, side=side)
        pipe = Mock()
        E.on_detection(det, {"market_ticker": "T", "side": side, "decision_t": 100.0, "current_price": 0.008,
                             "executable_size": 20.0, "reversal_condition": "ask rises 0.005 in 15 s at extreme"}, pipe)
        assert pipe.sent[0]["side"] == expect
