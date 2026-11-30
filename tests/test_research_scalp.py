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


def test_future_dated_and_stale_btc_reference_do_not_affect_inference():
    rows = [row(t, ref=100000 + t) for t in range(301)]
    times = [r["t"] for r in rows]
    for invalid_age in (-.001, 10):
        rows[-1]["ref_age"] = invalid_age
        f = sc.decision_features({}, rows, times, 300, "UP")
        assert f["sigma"] > 0
        assert f["fair"] is None and f["ret30"] is None
    assert sc.decision_features({}, rows[1:], times[1:], 0, "UP") is None
    assert not sc.fresh(row(0, age=-.001))


def test_thesis_feature_cache_does_not_reuse_later_fractional_row():
    import research_scalp_eval as ev
    m = _market(lambda t: .48)
    m["rows"].extend([row(200.1, ua=.52), row(200.4, ua=.60)])
    m["rows"].sort(key=lambda r: r["t"])
    mk = ev.Market(m)
    assert mk.features_at(200.4, "UP")["ask"] == .60
    assert mk.features_at(200.1, "UP")["ask"] == .52


def test_adaptive_hold_exit_never_reuses_a_missing_current_bid():
    import research_scalp2_exit as hold
    import research_scalp_eval as ev
    m = _market(lambda t: .48)
    m["rows"][42]["ub"] = None
    m["rows"][52]["quote_age"] = sc.MAX_QUOTE_AGE_S + 1
    mk = ev.Market(m)
    run = next(tr for tr in hold.trades(mk) if tr["d"] == 30 and tr["side"] == "UP")
    investigated = {t for t, _, _ in run["steps"]}
    assert 42 not in investigated and 52 not in investigated and 62 in investigated


def _market(ub_of_t, outcome=1):
    import research_scalp_eval as ev  # noqa: F401
    rows = []
    for t in range(0, 900):
        ub = ub_of_t(t)
        rows.append(row(t, ub=ub, ua=round(ub + 0.02, 2), db=round(1 - ub - 0.02, 2), da=round(1 - ub, 2),
                        ref=100000 + t * 0.5))
    return {"ticker": "T", "opens_at": "2026-11-20T00:00:00+00:00", "outcome": outcome, "fee_multiplier": 1.0,
            "rows": rows}


def test_replay_never_overlaps_positions_and_respects_cooldown():
    import research_scalp_eval as ev
    mk = ev.Market(_market(lambda t: 0.40 + 0.0003 * t))
    trades, signals, missed = ev.replay(mk, "S0_ALL", None, ("grid", 0.03, 0.10, 60))
    assert trades and signals == len(trades) + missed   # a price that rose before the fill is MISSED
    for a, b in zip(trades, trades[1:]):
        assert b["d"] >= a["d"] + ev.COOLDOWN_S - 0.01
    assert all(t["reason"] in ("TARGET", "STOP", "TIME") for t in trades)


def test_flat_market_loses_spread_and_fees_and_target_never_fires():
    import research_scalp_eval as ev
    mk = ev.Market(_market(lambda t: 0.48))
    trades, _, _ = ev.replay(mk, "S0_ALL", None, ("grid", 0.03, None, 30))
    assert trades and all(t["net"] == pytest.approx(0.48 - 0.50 - 0.02 - 0.02) for t in trades if t["side"] == "UP")
    assert all(t["reason"] == "TIME" for t in trades)


def test_settle_policy_pays_one_dollar_without_exit_fee():
    import research_scalp_eval as ev
    mk = ev.Market(_market(lambda t: 0.48, outcome=1))
    trades, _, _ = ev.replay(mk, "S0_ALL", None, ("settle", None, None, None))
    # no stop -> worst case is the whole entry cost; the $0.60 loss budget allows one ~52c position at a time
    assert len(trades) == 1 and all(t["reason"] == "SETTLE" for t in trades)
    won = [t for t in trades if t["side"] == "UP"]
    assert won and won[0]["net"] == pytest.approx(1 - won[0]["entry"] - sc.fee(won[0]["entry"]))


def test_entry_allowed_counts_open_worst_case_not_just_realised():
    assert sc.entry_allowed([], 0.0, 0.50, 1, 0.10, 1.0) == (True, None)
    assert sc.entry_allowed([(0.5, 1)] * 3, 0.0, 0.50, 1, 0.10, 1.0) == (False, "position cap")
    assert sc.entry_allowed([(0.9, 1), (0.9, 1)], 0.0, 0.50, 1, 0.10, 1.0) == (False, "outstanding cost cap")
    # realised -0.45, one open + one new position with 10c stops: -0.45 - 0.20 < -0.60 -> blocked before the loss is realised
    assert sc.entry_allowed([(0.5, 1)], -0.45, 0.50, 1, 0.10, 1.0) == (False, "loss budget")
    assert sc.entry_allowed([(0.5, 1)], -0.35, 0.50, 1, 0.10, 1.0) == (True, None)
    assert sc.entry_allowed([], 0.0, 0.50, 1, None, 1.0) == (True, None)
    assert sc.entry_allowed([(0.5, 1)], 0.0, 0.50, 1, None, 1.0) == (False, "loss budget")


def test_basis_never_uses_a_row_after_the_decision():
    rows = [row(t, ref=100000.0, strike=100050.0, ) for t in range(0, 400)]
    for r in rows[:20]:
        r["ref_age"] = 30.0                     # stale refs at the start: the first fresh one is at t=20
    times = [r["t"] for r in rows]
    assert sc.basis_and_sigma(rows, times, 15)[0] is None
    assert sc.basis_and_sigma(rows, times, 25)[0] == 50.0
