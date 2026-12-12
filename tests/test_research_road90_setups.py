from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_breakthrough as trial  # noqa: E402
import research_road90_setups as setups  # noqa: E402


def market(bids, depth=None):
    sizes = depth or {}
    return [{"t": t, "quote_age": 0, "ub": b, "ua": b + .02, "ubs": sizes.get(t, 10), "uas": 2,
             "db": .97 - b, "da": 1 - b, "dbs": 5, "das": 5} for t, b in bids]


def review(rows, at=90):
    return setups.recognize(rows, [r["t"] for r in rows], "UP", at, 1796688000)


def test_causal_sweep_proxy_sees_reclaim_and_never_uses_future_quotes():
    rows = market([(t, .37 if t == 80 else .40) for t in range(0, 96)], {80: 2})
    before = review(rows)
    rows[-1]["ub"], rows[-1]["ua"] = .80, .85
    assert review(rows) == before
    signals, flow, _, _ = before
    assert signals[60][setups.SETUPS.index("sweep_reversal_proxy")] == 1.
    assert not flow
    assert 120 not in signals and 180 not in signals


def test_30_second_samples_cannot_be_interpolated_into_setup_history():
    rows = market([(t, .40) for t in range(0, 121, 30)])
    signals, pressure, _, context = review(rows, 120)
    assert not signals and not pressure and context is None
    assert setups.group_vector(signals, (15, 30, 60)) is None


def test_same_level_quote_size_decline_is_exposed_without_order_flow_claim():
    rows = market([(t, .40) for t in range(0, 91)], {t: 2 for t in range(76, 91)})
    flags = review(rows)[0][60]
    assert flags[setups.SETUPS.index("bid_depth_withdrawal_proxy")] == 1.
    rows[-1]["ub"], rows[-1]["ua"] = .41, .42
    assert review(rows)[0][60][setups.SETUPS.index("bid_depth_withdrawal_proxy")] == 0.


def test_case_control_pairs_match_context_and_count_missing_labels():
    context = (8, 0, 0, 1, 1)
    flags = tuple(np.ones(len(setups.SETUPS)))
    absent = tuple(np.zeros(len(setups.SETUPS)))
    rows = [{"ticker": "case", "setup_context": context, "setup_flags": {60: flags},
             "labels": {"gross_hit_30c": 1, "gross_net_30c": .2}},
            {"ticker": "case", "setup_context": context, "setup_flags": {60: absent},
             "labels": {"gross_hit_30c": 0, "gross_net_30c": -.05}},
            {"ticker": "wrong_context", "setup_context": (8, 1, 0, 1, 1), "setup_flags": {60: absent},
             "labels": {"gross_hit_30c": 0, "gross_net_30c": -.05}},
            {"ticker": "matched", "setup_context": context, "setup_flags": {60: absent}, "labels": {}}]
    report = trial.setup_cases(rows, 30)["60s/sweep_reversal_proxy"]
    assert report["matched"] == 1 and report["matched_observed_hit_pairs"] == 0
    rows[-1]["labels"] = {"gross_hit_30c": 0, "gross_net_30c": 0.}
    verified = trial.setup_cases(rows, 30)["60s/sweep_reversal_proxy"]
    assert verified["hit_rate_case"] == 1. and verified["hit_rate_control"] == 0.
    assert verified["observed_net_difference"] == .2
