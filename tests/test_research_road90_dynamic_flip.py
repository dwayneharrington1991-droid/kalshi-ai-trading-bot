from datetime import datetime, timezone

import pytest

import research_road90_dynamic_flip as d
from research_road90_reversal_events import Point


def _sample(phase, i, bid=None, event=None, developing=False):
    price = .2 if i % 2 else .4
    price = price if bid is None else bid
    peak = price + (.02 if i % 2 else .17)
    future = (Point(33, 33, price, price + .01, 5, 5), Point(35, 35, peak, peak + .01, 5, 5),
              Point(40, 40, peak - .01, peak, 5, 5), Point(45, 45, price, price + .01, 5, 5))
    return d.Sample(f"{phase}-{i}", 100_000 + phase * 100_000 + i * 900, "UP", 0, 30, 15, price + .01,
                    price, (price, price + .01, .01, .96, 2., 2., .01 if i % 2 else -.02, 0., 0., 0., 0., 0., 0.),
                    future, event, developing, True, 1.)


def test_real_estimators_run_on_disjoint_synthetic_markets():
    phases = [[_sample(phase, i, event=36 if i % 2 else None) for i in range(30)] for phase in range(3)]
    report = d.evaluate(*phases)
    assert report["status"] == "DEVELOPMENT_ONLY"
    assert set(report["candidates"]) == {"quote_only", "book_precursors"}
    assert report["candidates"]["book_precursors"]["executable_target"]["all"]["opportunities"] == 30
    assert report["candidates"]["quote_only"]["market_cluster_mae_difference_vs_persistence"]["markets"] == 30
    with pytest.raises(ValueError, match="chronological"):
        d.evaluate(phases[1], phases[0], phases[2])


def test_peak_at_full_executable_range_not_capped_to_a_profit_band():
    p = _sample(0, 1)
    assert d.band(.001) == "0.1c or less"
    assert d.band(.007) == "0.5–1c"
    inflated = d.Sample(**{**p.__dict__, "future": (Point(44, 44, .995, .999, 2, 2),)})
    assert inflated.peak == .995


def test_warns_before_onset_and_keeps_delay_constraints():
    p = _sample(0, 1, event=38)
    after = _sample(0, 2, event=38, developing=True)
    report = d._warning_report([p, after], [.9, .9])
    assert report["counts"] == {"distinct_advance_warning": 1, "already_developing": 1}
    assert report["usable_at_assumed_2s_delivery"][5] == 1
    assert report["usable_at_assumed_2s_delivery"][10] == 0


def test_trade_replay_can_lose_the_target_during_manual_delay():
    p = _sample(0, 0)
    status, net = d._entry_exit(p, .53, 3)
    assert status == "target_executed" and net > 0
    status, net = d._entry_exit(p, .565, 3)
    assert status == "target_lost_to_delay" and net > 0
    assert d._entry_exit(d.Sample(**{**p.__dict__, "ask": .71}), .95, 3) == ("entry_above_cap", None)


def test_book_gap_keeps_horizon_unknown_and_lookback_causal():
    opened = datetime.fromtimestamp(1_800_000_000, timezone.utc)
    closed = datetime.fromtimestamp(opened.timestamp() + 900, timezone.utc)
    tape = [{"t": t, "quote_age": 0., "ub": .15 if t <= 30 else .35, "ua": .36 if t > 30 else .16,
             "ubs": 2, "uas": 2, "db": .63, "da": .64, "dbs": 2, "das": 2}
            for t in range(0, 55) if not 32 <= t <= 40]
    market = dict(opens_at=opened.isoformat(), closes_at=closed.isoformat(), ticker="M", fee_multiplier=1., rows=tape)
    candidate = next(p for p in d.rows(market, 15) if p.side == "UP" and p.t == 30)
    assert candidate.ask == .16 and candidate.features[0] == .15
    assert candidate.peak is None


def test_forecast_records_are_independent_of_assessment_outcomes():
    from dataclasses import replace

    phases = [[_sample(phase, i, event=36 if i % 2 else None) for i in range(30)] for phase in range(3)]
    first, changed = [], []
    d.evaluate(*phases, emit=first.append)
    other = [replace(row, future=(), event=None, reversal_known=False) for row in phases[-1]]
    d.evaluate(*phases[:2], other, emit=changed.append)
    assert len(first) == 60 and first == changed
    assert all(not row["actionable"] and row["research_only"] and "predicted_terminal_bid" in row for row in first)


def test_causally_observed_rebound_suppresses_anticipatory_warning():
    from dataclasses import replace

    row = replace(_sample(0, 1, event=37), prior_rebound=True)
    result = d._warning_report([row], [.99])
    assert result["counts"] == {} and result["missed_events"] == 1


def test_deadline_exit_cannot_use_pre_reaction_mark_or_settlement():
    from dataclasses import replace

    p = _sample(0, 0)
    assert d._entry_exit(p, .90, 3) == ("deadline_exit_unobserved", None)
    with_quotes = replace(p, exit_tail=(Point(47, 47, .9, .91, 2, 2), Point(48, 48, .31, .32, 2, 2)))
    status, net = d._entry_exit(with_quotes, .90, 3)
    assert status == "target_not_seen" and net < 0
    assert with_quotes.peak == p.peak


def test_spot_feature_comparison_matches_identical_opportunities():
    from dataclasses import replace

    phases = [[replace(_sample(phase, i, event=36 if i % 2 else None), btc_context=(float(i % 2),) * 10)
               for i in range(30)] for phase in range(3)]
    result = d.evaluate(*phases, include_spot=True)
    candidates = result["candidates"]
    assert set(candidates) == {"quote_only", "book_precursors", "book_plus_spot"}
    assert candidates["book_plus_spot"]["incremental_spot_vs_book"]["peak"]["markets"] == 30
    assert {x["executable_target"]["all"]["opportunities"] for x in candidates.values()} == {30}
    phases[-1][-1] = replace(phases[-1][-1], btc_context=None)
    with pytest.raises(ValueError, match="continuously covered"):
        d.evaluate(*phases, include_spot=True)


def test_above_cap_forecasts_do_not_enter_trade_economics():
    from dataclasses import replace

    sample = replace(_sample(0, 1), ask=.75, bid=.74)
    result = d._price_report([sample], [.95], [None])["all"]
    assert result["price_forecasts_above_entry_cap"] == 1 and result["hypothetical_entry_opportunities"] == 0
    assert result["manual_replay"][5]["conservative_net_per_proposed_entry"] is None


def test_peak_distribution_is_monotone_and_scored_as_prices():
    phases = [[_sample(phase, i, event=36 if i % 2 else None) for i in range(30)] for phase in range(3)]
    emitted = []
    result = d.evaluate(*phases, emit=emitted.append)
    for record in emitted:
        prices = list(record["peak_bid_quantiles"].values())
        assert len(prices) == len(d.QUANTILES) and sorted(prices) == prices
        assert "conditional_seconds_to_rebound" in record
    summary = result["candidates"]["quote_only"]
    assert summary["peak_quantile_calibration"][.90]["scored"] == 30
    assert summary["conditional_onset_time"]["events"] == 15
