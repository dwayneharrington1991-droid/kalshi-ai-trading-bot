"""Software tests for the touch-label adapter. Synthetic candidates only."""
import research_road90_labels as L


def test_resolved_touch_labels_pass_through_as_binary():
    c = {"hit_180s_25c": 1}
    assert L.touch_label(c, 180, 25) == 1
    assert L.touch_label({"hit_180s_25c": 0}, 180, 25) == 0


def test_unresolved_is_excluded_not_converted_to_zero():
    rows, counts = L.adapt([{"hit_180s_25c": 1}, {}, {"hit_180s_25c": None}], 180, 25)
    assert counts == {"resolved": 1, "unresolved_excluded": 2}
    assert [y for _, y in rows] == [1]


def test_mismatch_is_recorded_for_an_up_move_without_touch():
    # mid rose but the executable bid never reached entry + 25c: mid label 1, touch label 0
    candidate = {"hit_180s_25c": 0, "mid_up_at_horizon": 1}
    assert L.touch_label(candidate, 180, 25) == 0
    assert candidate["mid_up_at_horizon"] == 1
    assert "disagree" in L.MISMATCH_NOTE
