from collections import Counter
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_executable_sell as sell  # noqa: E402


def quote(t, bid=.39, ask=.40):
    return {"t": t, "ub": bid, "ua": ask, "ubs": 1, "uas": 1, "quote_age": 0}


SAMPLE = {"ticker": "KXBTC15M-A", "opened": 0, "decision": 90, "side": "UP", "ask": .40}


def scenario(rows):
    return sell.opportunity(SAMPLE, rows, [r["t"] for r in rows], 1., (95, .40), 180, 5, .65)


def test_future_exit_receipt_changes_label_without_changing_sell_features():
    rows = [quote(t) for t in range(60, 276)]
    base = scenario(rows)
    rows[155 - 60] = quote(155, .52, .53)
    after = scenario(rows)
    assert base.checks[0].features == after.checks[0].features
    assert after.checks[0].sell_net > base.checks[0].sell_net
    assert after.checks[0].edge < base.checks[0].edge
    early, triggered = sell.dynamic_exit(after, [-.1, 0., 0., 0.], .02)
    assert triggered and early == after.checks[0].sell_net


def test_target_before_checkpoint_uses_delayed_bid_and_prevents_double_exit():
    rows = [quote(t) for t in range(60, 276)]
    rows[140 - 60] = quote(140, .66, .67)
    rows[145 - 60] = quote(145, .51, .52)
    item = scenario(rows)
    assert item.checks == []
    assert item.baseline["target_stop"] == pytest.approx(.07)
    assert sell.dynamic_exit(item, [], 0.) == (item.baseline["target_stop"], False)


def test_unknown_earlier_path_does_not_turn_into_verified_wait_or_profit():
    rows = [quote(t) for t in range(60, 276) if not 120 <= t <= 132]
    item = scenario(rows)
    assert item.baseline["fixed_time"] is not None
    assert item.baseline["target_stop"] is None
    assert item.checks == []
    measured = sell.measure([item], None, {0: []}, .02)
    assert measured["pnl_unresolved"] == 1
    assert measured["conservative_delta_per_opportunity"] == 0


def test_sampling_can_hide_both_quotes_and_changes_with_phase_alignment():
    rows = [quote(t) for t in range(60, 310)]
    times = [r["t"] for r in rows]
    for offset, expected in ((0, 0), (5, 1)):
        sparse = sell.sparse_snapshots(rows, offset)
        report = Counter()
        sell.receipt_coverage(report, SAMPLE, rows, times, sparse, [r["t"] for r in sparse], 180, 5)
        assert report["full_entry_observed"] == report["full_horizon_bid_observed"] == 1
        assert report["30s_entry_observed"] == report["30s_horizon_bid_observed"] == expected


def test_missing_delayed_exit_is_kept_when_the_model_triggers():
    trial = sell.Opportunity("KXBTC15M-A", 0, "filled", .43, .58, {"target_stop": .20},
                            [sell.Checkpoint((.40,), None, None), sell.Checkpoint((.30,), -.10, .30)])
    assert sell.dynamic_exit(trial, [-.05, -.10], .02) == (None, True)
    report = sell.measure([trial], None, {0: [-.05, -.10]}, .02)
    assert report["early_exit_triggers"] == report["pnl_unresolved"] == 1
    assert report["conservative_delta_per_opportunity"] == pytest.approx(-.63)
