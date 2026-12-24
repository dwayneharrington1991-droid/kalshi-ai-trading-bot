from research_road94_horizon_hit_audit import target_touch
from research_road94_horizon_kalshi import replay


def tape():
    return [{"t": float(t), "receipt_t": float(t), "quote_age": 0.,
             "ub": .24 if t < 14 else .51, "ua": .25 if t < 14 else .52,
             "ubs": 10., "uas": 10.} for t in range(25)]


def test_late_touch_does_not_leak_into_shorter_horizon_and_same_result_can_be_valid():
    rows = tape()
    times = [q["t"] for q in rows]
    assert target_touch(rows, times, "UP", 0, 10, .50) is False
    assert target_touch(rows, times, "UP", 0, 20, .50) is True
    assert target_touch(rows, times, "UP", 0, 23, .50) is True
    assert target_touch(rows, times, "UP", 0, 20, .52) is False


def test_gap_never_becomes_a_confirmed_miss_and_late_receipt_is_excluded():
    rows = [q for q in tape() if q["t"] in (0., 1., 11., 14.)]
    assert target_touch(rows, [q["t"] for q in rows], "UP", 0, 10, .50) is None
    assert target_touch(rows, [q["t"] for q in rows], "UP", 0, 15, .50) is True


def test_published_replay_cost_gate_explains_a_collapsed_horizon_scenario():
    rows = tape()
    times = [q["t"] for q in rows]
    # Existing PR #44 compares ask plus slippage with the raw decision ask.
    def run(h, slippage):
        return replay(rows, times, "UP", 0., 0., h, .25, .50, 0., 3, slippage).status

    assert [run(h, 0.) for h in (10, 20)] == ["deadline", "target"]
    assert [run(h, .005) for h in (10, 20)] == ["entry_repriced", "entry_repriced"]
