"""SCALP1: causal fills at executable asks, exits at executable bids after latency, Kalshi fees, no invented depth."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp as sc  # noqa: E402


def row(t, ub=0.48, ua=0.50, db=0.50, da=0.52, size=50, age=1.0, ref=100000.0, strike=100000.0):
    return {"t": t, "engine": 0.5, "quote_age": age, "ref": ref, "ref_age": 1.0, "strike": strike,
            "ub": ub, "ua": ua, "ubs": size, "uas": size, "db": db, "da": da, "dbs": size, "das": size,
            **{f: None for f in sc.FEATURES}}


def test_fee_matches_kalshi_quadratic_rounded_up():
    assert sc.fee(0.50) == 0.02          # 0.07 * .25 = .0175 -> 2 cents
    assert sc.fee(0.20) == 0.02          # .0112 -> 2 cents
    assert sc.fee(0.05) == 0.01          # .003325 -> 1 cent
    assert sc.fee(0.50, qty=4) == 0.07   # .07 exactly stays .07


def test_entry_fills_after_latency_at_or_better_than_decision_ask_only():
    rows = [row(0), row(10, ua=0.50), row(11, ua=0.50), row(12.5, ua=0.49), row(14, ua=0.40)]
    times = [r["t"] for r in rows]
    assert sc.fill_entry(rows, times, 10, "UP") == (3, 0.49)        # first quote at/after 10 + 2 s latency
    rows[3]["ua"] = 0.53                                              # price ran away -> missed, not filled worse
    assert sc.fill_entry(rows, times, 10, "UP") is None


def test_entry_needs_displayed_size_and_a_fresh_decision_quote():
    rows = [row(0), row(10), row(12.5, size=0)]
    times = [r["t"] for r in rows]
    assert sc.fill_entry(rows, times, 10, "UP") is None              # touch size 0 -> no invented depth
    rows = [row(0), row(10, age=30), row(12.5)]
    assert sc.fill_entry(rows, [r["t"] for r in rows], 10, "UP") is None   # stale quote at decision


def test_net_path_uses_executable_bids_and_both_fees():
    rows = [row(0), row(10), row(12.5, ua=0.50), row(20, ub=0.60), row(30, ub=0.60, size=0), row(40, ub=0.45)]
    times = [r["t"] for r in rows]
    k, a = sc.fill_entry(rows, times, 10, "UP")
    p = sc.net_path(rows, times, k, a, "UP", 1.0)
    assert [t for t, _ in p] == [7.5, 27.5]                          # size-0 bid skipped
    assert p[0][1] == pytest.approx(0.60 - 0.50 - 0.02 - 0.02)
    assert p[1][1] == pytest.approx(0.45 - 0.50 - 0.02 - 0.02)


def test_down_side_uses_down_book_and_settlement_has_no_exit_fee():
    rows = [row(0), row(10, da=0.20), row(12.5, da=0.20), row(20, db=0.35)]
    times = [r["t"] for r in rows]
    k, a = sc.fill_entry(rows, times, 10, "DOWN")
    assert a == 0.20
    assert sc.net_path(rows, times, k, a, "DOWN", 1.0)[0][1] == pytest.approx(0.35 - 0.20 - 0.02 - 0.02)
    assert sc.settle_net(0, "DOWN", 0.20, 1.0) == pytest.approx(1 - 0.20 - 0.02)
    assert sc.settle_net(1, "DOWN", 0.20, 1.0) == pytest.approx(-0.22)
    assert sc.settle_net(None, "DOWN", 0.20, 1.0) is None


def test_sell_decision_fills_after_latency():
    rows = [row(0), row(10, ub=0.70), row(11, ub=0.70), row(12.2, ub=0.55)]
    times = [r["t"] for r in rows]
    t, net = sc.sell_at(rows, times, 10, "UP", 0.50, 1.0)
    assert t == 12.2 and net == pytest.approx(0.55 - 0.50 - 0.02 - 0.02)   # not the 0.70 seen at the decision


def test_features_never_use_quotes_after_the_decision():
    rows = [row(t, ref=100000 + t) for t in range(0, 400, 1)]
    times = [r["t"] for r in rows]
    a = sc.decision_features({}, rows, times, 300, "UP")
    rows2 = rows[:301] + [row(t, ub=0.9, ua=0.95, ref=200000) for t in range(301, 400)]
    b = sc.decision_features({}, rows2, [r["t"] for r in rows2], 300, "UP")
    assert a == b
    assert a["ret60"] > 0 and sc.decision_features({}, rows, times, 300, "DOWN")["ret60"] < 0
