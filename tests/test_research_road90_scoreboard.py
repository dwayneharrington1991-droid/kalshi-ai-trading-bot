"""Scoreboard tests on synthetic ledger rows. No real scoring. Profit is always labelled hypothetical."""
import research_road90_scoreboard as S


def _row(p, outcome, h=10):
    return {"probability": p, "outcome": outcome, "horizon_s": h}


def test_small_cell_reports_insufficient_and_no_rate():
    rows = [_row(0.4, "reversal") for _ in range(20)]
    out = S.accuracy_board(rows)
    assert out[0]["status"] == "insufficient" and "observed_rate" not in out[0] and "brier" not in out[0]


def test_large_cell_reports_rate_and_brier():
    rows = [_row(0.4, "reversal" if i % 2 else "none") for i in range(200)]
    out = S.accuracy_board(rows)
    cell = [c for c in out if c["cohort"] == "0.35-0.45"][0]
    assert cell["status"] == "ok" and abs(cell["observed_rate"] - 0.5) < 1e-9 and cell["brier"] > 0


def test_unresolved_rows_are_excluded():
    rows = [_row(0.4, None) for _ in range(300)]
    assert S.accuracy_board(rows) == []


def test_pnl_is_always_labelled_hypothetical_and_floored():
    rows = [{"outcome": "reversal"}] * 5
    out = S.hypothetical_pnl(rows, 0.40, 1)
    assert out["status"] == "insufficient" and out["label"] == "HYPOTHETICAL"


def test_pnl_large_sample_is_labelled_not_realized():
    rows = [{"outcome": "reversal" if i % 2 else "none"} for i in range(200)]
    out = S.hypothetical_pnl(rows, 0.40, 1)
    assert out["status"] == "ok" and "not realized" in out["label"]
