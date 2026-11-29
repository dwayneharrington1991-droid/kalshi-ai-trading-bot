"""LAST 2 MIN FLIP: settlement-average math, leader vs flip, known part of the window, no outcome fitting."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import research_last2_flip as fl  # noqa: E402


def test_far_from_strike_with_time_left_is_unlikely_to_flip():
    leader, p, _ = fl.flip_probability(0, 0, 60100.0, 60000.0, 1.0, 120)
    assert leader == "UP" and p < 1e-3


def test_at_the_strike_flip_is_a_coin():
    _, p, _ = fl.flip_probability(0, 0, 60000.0, 60000.0, 2.0, 120)
    assert abs(p - 0.5) < 1e-9


def test_observed_part_of_the_average_dominates_late():
    # 45 s of the 60 s window already averaged $20 above strike; price now $5 below with 15 s left.
    known = 45 * 60020.0
    leader, p, mean = fl.flip_probability(known, 45, 59995.0, 60000.0, 2.0, 15)
    assert leader == "UP" and mean > 60000 and p < 0.2
    # The same instantaneous price with the whole window still ahead favours DOWN.
    leader2, _, _ = fl.flip_probability(0, 0, 59995.0, 60000.0, 2.0, 120)
    assert leader2 == "DOWN"


def test_evaluate_reports_counts_and_never_fits():
    rows = [{"tau": 120, "ticker": str(i), "p_flip": .1, "official_flip": int(i < 2)} for i in range(10)]
    r = fl.evaluate(rows)[120]
    assert r["n"] == 10 and r["flips"] == 2 and abs(r["brier_flipg"] - (2 * .81 + 8 * .01) / 10) < 1e-12
    assert fl.evaluate([])[15] == {"n": 0}
