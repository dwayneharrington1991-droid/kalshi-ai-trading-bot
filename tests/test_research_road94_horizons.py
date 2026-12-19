import numpy as np
import pytest

from research_road94_horizon_kalshi import replay
from research_road94_horizon_precursors import first_events, score_policy


def quotes():
    return [{"t": float(second), "receipt_t": float(second), "quote_age": 0.,
             "ua": .30 if second < 7 else .66, "ub": .29 if second < 7 else .65,
             "uas": 4., "ubs": 4.} for second in range(40)]


def replay_up(rows, **kwargs):
    return replay(rows, [row["t"] for row in rows], side="UP", decision=0., locked=0., horizon=20,
                  ask=.30, target=.60, multiplier=1., delay=3, slippage=0., **kwargs)


def test_executable_replay_respects_manual_delay_and_fees():
    output = replay_up(quotes())
    assert output.status == "target"
    assert output.hit_seconds == 10.
    assert output.net == pytest.approx(.31)
    control = replay_up(quotes(), early_exit=False)
    assert control.status == "deadline"
    assert control.net == output.net


def test_gap_and_price_disappearance_cannot_become_executed():
    rows = [q for q in quotes() if q["t"] <= 3 or q["t"] >= 12]
    assert replay_up(rows).status == "path_unobserved"
    rows = quotes()
    rows[10]["ub"] = .50
    assert replay_up(rows).status == "target_repriced"


def test_spot_first_passage_excludes_unknown_and_disallows_late_warning_credit():
    paths = np.array([[-1., -2., 0., 6.], [-1., -2., 0., 6.], [-6., -2., 0., 6.]])
    observed = np.full_like(paths, True, dtype=bool)
    observed[1, 2] = False
    hit, missing, lead, crossing = first_events(paths, observed, np.full(3, 5.))
    assert hit.tolist() == [True, False, False]
    assert missing.tolist() == [False, True, False]
    assert lead[0] == 2
    summary = score_policy(np.ones(3), np.array([0, 900, 1800]), hit, missing, lead, crossing, .94)
    assert summary["cases"][3]["correct"] == 0
    assert summary["unknown_calls"] == 1


def test_market_scoring_separates_unknown_precision_recall_and_paired_sell():
    from research_road94_horizon_kalshi import Result, summarize

    target = Result("target", .20, 12.)
    deadline = Result("deadline", .10)
    unknown = Result("exit_unobserved")
    event = ("market-1", "UP", 20.)
    summary = summarize([
        ("market-1", target, deadline, .95, 11., 16., event),
        ("market-1", target, deadline, .96, 14., 16., event),
        ("market-2", unknown, unknown, .95, 9., None, None),
    ])
    assert summary["qualified_warnings"] == 2
    assert summary["qualified_precision_all_warnings"] == .5
    assert summary["qualified_unresolved"] == 1
    assert summary["reversal_recall_within_candidate_ledger"] == 1
    assert summary["mean_deadline_control_net_dollars"] == .10
