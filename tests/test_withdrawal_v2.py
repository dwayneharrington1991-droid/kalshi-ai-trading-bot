"""Repaired liquidity withdrawal (v2): consistent multi-level depth only, bounded; v1 and model inputs unchanged."""
from datetime import datetime, timedelta, timezone

import pytest

from src.signals_display import intelligence as it
from src.signals_display import learning

T0 = datetime(2026, 11, 29, 3, 0, 0, tzinfo=timezone.utc)


def _feed(mi, source, depths, levels, step=0.25, start=0.0, price=60000.0):
    for i, (d, lv) in enumerate(zip(depths, levels)):
        at = T0 + timedelta(seconds=start + i * step)
        mi.ingest(source, price + i * 0.01, event_at=at.isoformat(), received_at=at.isoformat(),
                  bid_depth=d / 2, ask_depth=d / 2, depth_levels=lv, kind="quote", session_id="s")


def test_live_failure_mode_v1_explodes_on_top_of_book_v2_uses_the_20_level_book():
    mi = it.MarketIntelligence()
    n = 80                                                     # 20 s, 4 observations per second
    cb = [1.5] * 20 + [0.0002] * 4 + [1.5] * (n - 24)          # Coinbase best sizes: tiny at the 15 s window start
    kr = [20.0] * 40 + [18.0] * (n - 40)                       # Kraken 20-level depth: 20 -> 18 BTC inside the window
    _feed(mi, "Coinbase BTC/USD stream", cb, [1] * n)
    _feed(mi, it.WITHDRAWAL_V2_DEPTH_SOURCE, kr, [20] * n, start=0.01)
    now = T0 + timedelta(seconds=(n - 1) * 0.25 + 0.02)
    s = mi.summarize(now, primary_source="Coinbase BTC/USD stream")
    v1 = s["candidate_features"]["micro_15s_liquidity_withdrawal_fraction"]
    v2 = s["candidate_features"]["micro_15s_liquidity_withdrawal_fraction_v2"]
    assert v1 is not None and v1 < -1000                       # the original definition reproduces the live defect
    assert v2 == pytest.approx(1 - 18.0 / 20.0)                # manual: 10% of the 20-level depth withdrawn
    assert "Kraken BTC/USD stream" in s["feature_availability"]["micro_15s_liquidity_withdrawal_fraction_v2"]


class B:                                                      # minimal stand-in for a half-second bin
    def __init__(self, levels, first, last, at, mixed=False):
        self.ml_levels, self.ml_first_depth, self.ml_depth, self.ml_depth_at, self.ml_mixed = levels, first, last, at, mixed


def test_v2_rules_manual_values_and_bounds():
    assert it.withdrawal_v2([B(20, 10.0, 9.0, 99.0), B(20, 9.0, 6.0, 100.0)], 100.0) == pytest.approx(0.4)
    assert it.withdrawal_v2([B(20, 10.0, 10.0, 99.0), B(20, 10.0, 50.0, 100.0)], 100.0) == -1.0     # bounded
    assert it.withdrawal_v2([B(20, 10.0, 9.0, 99.0), B(25, 9.0, 6.0, 100.0)], 100.0) is None          # mixed scope
    assert it.withdrawal_v2([B(20, 10.0, 6.0, 100.0, mixed=True)], 100.0) is None                     # mixed in bin
    assert it.withdrawal_v2([B(20, 0.5, 6.0, 100.0)], 100.0) is None                                   # tiny start
    assert it.withdrawal_v2([B(20, 10.0, 6.0, 90.0)], 100.0) is None                                   # stale
    assert it.withdrawal_v2([B(None, None, None, None)], 100.0) is None                                # no ML depth


def test_one_level_depth_never_enters_v2():
    mi = it.MarketIntelligence()
    _feed(mi, "Coinbase BTC/USD stream", [0.001] + [3.0] * 79, [1] * 80)
    now = T0 + timedelta(seconds=20)
    s = mi.summarize(now, primary_source="Coinbase BTC/USD stream")
    assert s["candidate_features"]["micro_15s_liquidity_withdrawal_fraction_v2"] is None
    assert s["sources"]["Coinbase BTC/USD stream"]["windows"]["15s"]["features"]["liquidity_withdrawal_fraction_v2"] is None


@pytest.mark.parametrize(("last", "at"), [(0, 100), (-1, 100), (float("nan"), 100), (10, 100.001), (10, None)])
def test_v2_does_not_interpret_empty_invalid_or_future_books_as_withdrawal(last, at):
    assert it.withdrawal_v2([B(20, 10, last, at)], 100) is None


def test_all_four_windows_reject_tiny_top_of_book_as_multilevel_depth():
    mi = it.MarketIntelligence()
    depths = [2.0] * 261
    for seconds in (5, 15, 30, 60):
        i = (65 - seconds) * 4
        depths[i:i + 2] = [.0002, .0002]
    _feed(mi, "Coinbase BTC/USD stream", depths, [1] * len(depths))
    _feed(mi, it.WITHDRAWAL_V2_DEPTH_SOURCE, [20.0] * len(depths), [20] * len(depths))
    report = mi.summarize(T0 + timedelta(seconds=65), primary_source="Coinbase BTC/USD stream")
    for horizon in ("5s", "15s", "30s", "1m"):
        key = f"micro_{horizon}_liquidity_withdrawal_fraction"
        assert report["candidate_features"][key] < -1000
        assert report["candidate_features"][key + "_v2"] == pytest.approx(0)


def test_extra_v2_keys_do_not_change_any_model_input_vector():
    prep = {"names": ["micro_15s_liquidity_withdrawal_fraction", "return_1m"], "means": [-0.04, 0.0], "scales": [0.49, 1.0]}
    base = {"micro_15s_liquidity_withdrawal_fraction": -3.0, "return_1m": 0.001}
    extra = dict(base, micro_15s_liquidity_withdrawal_fraction_v2=0.1, micro_1m_liquidity_withdrawal_fraction_v2=-0.2)
    assert learning.transform(base, prep) == learning.transform(extra, prep)


def test_opening_record_freezes_v2_beside_values_not_inside():
    import inspect
    from src.signals_display import prediction_engine as pe
    src = inspect.getsource(pe._opening_features)
    import re
    block = src.split("shadow_values = {}")[1].split("return {")[0]
    assert '"shadow_values": shadow_values' in src and not re.search(r"(?<!shadow_)values\[", block)
    from src.signals_display import features
    assert not any(name.endswith("_v2") for name in features.FEATURES)      # learning/model feature set unchanged
