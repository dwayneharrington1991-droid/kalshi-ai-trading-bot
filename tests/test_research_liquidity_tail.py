from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from research_liquidity_tail import confirms, statistics  # noqa: E402


def test_depth_and_spread_require_distinct_causal_receipts():
    rows = [{"t": 90, "quote_age": 0., "ub": .4, "ua": .42, "ubs": 10, "uas": 2},
            {"t": 100, "quote_age": 0., "ub": .36, "ua": .41, "ubs": 4, "uas": 2},
            {"t": 101, "quote_age": 0., "ub": .36, "ua": .37, "ubs": 100, "uas": 2}]
    assert confirms(rows[:2], [90, 100], "UP", 1)
    assert confirms(rows, [90, 100, 101], "UP", 1)
    rows[1]["quote_age"] = 6.
    assert not confirms(rows, [90, 100, 101], "UP", 1)


def test_tail_counts_unknown_and_large_loss_without_calling_missed_entries_wins():
    rows = [{"net": None, "lower": -.42, "entry": "UNVERIFIABLE"},
            {"net": .06, "lower": .06, "entry": "FILLED"},
            {"net": -.11, "lower": -.11, "entry": "FILLED"},
            {"net": 0., "lower": 0., "entry": "MISSED"}]
    report = statistics(rows)
    assert report["verified_wins"] == report["verified_losses_10c_or_more"] == report["unknown_paths"] == 1
    assert report["conservative_mean_net"] < 0


def test_reversal_confirmation_tracks_the_same_direction_and_past_only():
    from research_liquidity_tail import confirms_reversal

    rows = [
        {"t": 80, "quote_age": 0, "ub": .40, "ua": .42, "ubs": 9, "uas": 2},
        {"t": 90, "quote_age": 0, "ub": .38, "ua": .42, "ubs": 5, "uas": 5},
        {"t": 100, "quote_age": 0, "ub": .35, "ua": .41, "ubs": 2, "uas": 9},
    ]
    assert confirms_reversal(rows, [80, 90, 100], "UP", 2)
    assert not confirms_reversal(rows, [80, 90, 100], "DOWN", 2)
    rows[0]["quote_age"] = 7
    assert not confirms_reversal(rows, [80, 90, 100], "UP", 2)
