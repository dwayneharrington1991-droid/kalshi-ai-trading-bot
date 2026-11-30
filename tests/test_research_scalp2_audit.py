"""SCALP2 development labels and calibration on synthetic evidence only."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp2 as study  # noqa: E402
import research_scalp2_entry as entry  # noqa: E402
from tests.test_research_scalp import row
from types import SimpleNamespace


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


@pytest.mark.parametrize("delay", entry.HUMAN_LATENCIES)
def test_human_delay_uses_quote_observation_not_journal_row_time(delay):
    arrival = 30 + delay
    rows = [row(30), row(arrival, ua=.46, age=1), row(arrival + 1, ua=.49, age=0)]
    market = SimpleNamespace(rows=rows, times=[r["t"] for r in rows])
    assert entry.fill(market, 30, "UP", delay, "ask") == (2, .49)
    assert entry.fill(market, 29, "UP", delay, "ask") is None


def test_resting_price_proxy_rejects_fractional_depth_and_old_observations():
    rows = [row(30), row(33, ua=.44, age=1), row(34, ua=.44, size=.5, age=0)]
    market = SimpleNamespace(rows=rows, times=[r["t"] for r in rows])
    assert entry.fill(market, 30, "UP", 3, "rest_bid") is None


def test_exit_latency_cannot_sell_on_a_quote_observed_before_arrival():
    rows = [row(35, age=0), row(40, ub=.80, age=0), row(43, ub=.80, age=2), row(44, ub=.52, age=0)]
    market = SimpleNamespace(rows=rows, times=[r["t"] for r in rows], fm=1, m={"outcome": 0})
    result = entry.exit_result(market, 0, .50, "UP", 3)
    assert result[1] == 44 and result[3] == "TARGET"
    assert not study.target_label(result, 35, 240)


@pytest.mark.parametrize("opens", [
    ("2026-11-24T09:15:00Z", "2026-11-24T09:29:00Z"),
    ("2026-11-24T09:15:00Z", "2026-11-24T09:31:00Z"),
])
def test_synthetic_export_cannot_overlap_development_or_protected_contracts(monkeypatch, opens):
    rows = [{"opens_at": at, "ticker": str(i)} for i, at in enumerate(opens)]
    monkeypatch.setattr(study.sc, "load", lambda _: iter(rows))
    with pytest.raises(ValueError, match="overlapping"):
        study.dev_markets("fixture", "2026-11-24T09:45:00Z")


def test_after_cost_expectancy_includes_missed_signals_and_tracks_drawdown_by_market():
    chronology = {"early": 0, "drawdown": 900, "recover": 1800}
    net = {"recover": (.10, 1), "early": (.02, 1), "drawdown": (-.05, 1)}
    trials = {"early": 2, "drawdown": 3, "recover": 1}
    metrics = entry.signal_economics(net, trials, chronology, filled=3, resolved=3)
    assert metrics["net_per_signal"] == pytest.approx(.07 / 6)
    assert metrics["market_close_max_drawdown"] == pytest.approx(.05)
    assert metrics["net_per_signal_ci95"][0] <= metrics["net_per_signal"]
    missing = entry.signal_economics(net, trials, chronology, filled=4, resolved=3)
    assert missing == {"net_per_signal": None, "net_per_signal_ci95": [None, None],
                       "market_close_max_drawdown": None}
