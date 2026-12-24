"""MASTER online forward-only weighting: causality, convergence, tamper-evident trail. Synthetic outcomes only."""
import json
import math
import random
import pytest
import research_road90_master_online as O


def test_good_engine_gains_weight_bad_engine_loses(tmp_path):
    ow = O.OnlineWeights(["good", "bad"], trail=tmp_path / "t.jsonl")
    rnd = random.Random(1)
    for i in range(200):
        y = int(rnd.random() < 0.5)
        t = 1000.0 + 10 * i
        ow.update({"good": 0.85 if y else 0.15, "bad": 0.4}, y, decision_t=t, resolved_t=t + 5)
        ow.weights_at(t + 10)          # next decision: the outcome has resolved by then
    assert ow.weights["good"] > 0.9 and ow.weights["bad"] >= O.FLOOR
    assert abs(sum(ow.weights.values()) - 1.0) < 1e-9


def test_outcome_not_applied_before_its_resolution_time():
    ow = O.OnlineWeights(["A", "B"])
    before = ow.weights_at(1000.0)
    ow.update({"A": 0.9, "B": 0.1}, 1, decision_t=999.0, resolved_t=1001.0)
    assert ow.weights_at(1000.5) == before          # resolved at 1001: must not count for a decision at 1000.5
    assert ow.weights_at(1001.0) != before          # resolved at 1001: counts from 1001 on


def test_outcome_resolved_before_its_decision_is_refused():
    ow = O.OnlineWeights(["A", "B"])
    with pytest.raises(ValueError, match="before its decision"):
        ow.update({"A": 0.6, "B": 0.4}, 1, decision_t=1000.0, resolved_t=999.0)


def test_decisions_must_be_time_ordered():
    ow = O.OnlineWeights(["A", "B"])
    ow.weights_at(1000.0)
    with pytest.raises(ValueError, match="non-decreasing"):
        ow.weights_at(999.0)


def test_trail_verifies_and_detects_tampering(tmp_path):
    p = tmp_path / "t.jsonl"
    ow = O.OnlineWeights(["A", "B"], trail=p)
    for i in range(5):
        ow.update({"A": 0.7, "B": 0.4}, i % 2, decision_t=100.0 + i, resolved_t=100.0 + i)
    ow.weights_at(200.0)
    assert O.verify(p) == (True, "5 entries verified")
    lines = p.read_text(encoding="utf-8").splitlines()
    e = json.loads(lines[2]); e["outcome"] = 1 - e["outcome"]
    lines[2] = json.dumps(e, sort_keys=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, msg = O.verify(p)
    assert not ok and "altered" in msg


def test_trail_replays_to_identical_state(tmp_path):
    p = tmp_path / "t.jsonl"
    ow = O.OnlineWeights(["A", "B"], trail=p)
    for i in range(7):
        ow.update({"A": 0.8, "B": 0.3}, i % 2, decision_t=10.0 + i, resolved_t=10.0 + i)
    ow.weights_at(100.0)
    reloaded = O.OnlineWeights(["A", "B"], trail=p)
    assert all(math.isclose(reloaded.weights[k], ow.weights[k], rel_tol=1e-12) for k in ow.weights)
