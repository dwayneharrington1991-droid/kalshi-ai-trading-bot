"""SCALP2 development labels and calibration on synthetic evidence only."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp2 as study  # noqa: E402


@pytest.mark.parametrize(
    "exit_result,expected",
    [((.06, 119, 19, "TARGET"), True),
     ((.03, 119, 19, "TARGET"), False),
     ((.08, 121, 21, "TARGET"), False),
     ((.50, 119, 19, "TARGET_NO_BID_SETTLED"), False),
     (None, None)],
)
def test_target_requires_net_at_the_executed_bid_within_the_horizon(exit_result, expected):
    assert study.target_label(exit_result, 100, 20) == expected


def test_calibration_counts_tied_probabilities_once():
    groups = study.calibration_deciles(np.array([.2, .2, .2, .5, .5]), np.array([0, 1, 0, 1, 0]))
    assert sum(n for _, _, n in groups) == 5
    assert sum(n * observed for _, observed, n in groups) == 2


def test_threshold_oof_folds_never_fit_on_later_markets():
    groups = np.array(list(reversed([f"market-{i}" for i in range(24)] * 2)))
    opens = {f"market-{i}": 900 * i for i in range(24)}
    folds = list(study.past_only_folds(groups, opens))
    assert len(folds) == 5
    for train, validation in folds:
        assert max(opens[k] + 900 for k in groups[train]) < min(opens[k] for k in groups[validation])


def test_development_split_uses_absolute_time_and_blocks_duplicate_markets(monkeypatch):
    rows = [
        {"opens_at": "2026-11-24T08:45:00-01:00", "ticker": "protected"},
        {"opens_at": "2026-11-24T11:30:00+02:00", "ticker": "eligible"},
        {"opens_at": "2026-11-24T09:15:00+00:00", "ticker": "earlier"},
    ]
    monkeypatch.setattr(study.sc, "load", lambda _: iter(rows))
    train, validation, first = study.dev_markets("fixture", "2026-11-24T09:45:00Z")
    assert train == {"earlier"} and validation == {"eligible"}
    assert first == "2026-11-24T09:30:00+00:00"
    rows.append(rows[-1].copy())
    with pytest.raises(ValueError, match="duplicate development"):
        study.dev_markets("fixture", "2026-11-24T09:45:00Z")
