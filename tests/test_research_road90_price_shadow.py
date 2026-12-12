"""Shadow contract-price wiring tests (R90-210): causal resampling, end-to-end shadow log, injected forecaster."""
import json
import numpy as np
import pytest
import research_road90_price_shadow as PS
import research_road90_shadow as SH


def lv(bid, ask):
    levels = np.zeros((10, 4))
    levels[0] = [bid, 1.0, ask, 1.0]
    return levels


def test_grid_uses_only_states_at_or_before_each_grid_time():
    states = [(0.0, lv(0.40, 0.42)), (5.0, lv(0.50, 0.52))]
    values, used = PS.mid_context(states, decision_t=6.0, length=4, step_s=1.0)
    assert all(u <= 6.0 for u in used)
    # grid 3,4,5,6: 3 and 4 see the mid from t=0; 5 and 6 see the t=5 mid
    assert values[0] == pytest.approx(0.41) and values[-1] == pytest.approx(0.51)


def test_no_valid_mid_before_grid_start_gives_short_context():
    states = [(10.0, lv(0.40, 0.42))]
    values, _ = PS.mid_context(states, decision_t=12.0, length=5, step_s=1.0)
    assert len(values) < 5   # early grid points have no causal mid; the adapter then abstains


def fake_forecaster(values, steps):
    n = int(steps)
    return {"model": "tirex", "abstain": False, "abstain_reason": None, "horizon": n,
            "median": [0.5] * n, "quantiles": [[0.4, 0.5, 0.6] for _ in range(n)], "_ctx_len": len(values)}


def fake_snapshot(paths, ticker, t):
    return [(0.0, lv(0.40, 0.42)), (1.0, lv(0.44, 0.46))], 0


def test_tick_fn_produces_contract_price_record_without_probability():
    fn = PS.make_tick_fn([], "KXBTC15M-T", fake_forecaster, horizon_s=5.0, step_s=1.0, length=8,
                         model_digest="d" * 64, snapshot_fn=fake_snapshot)
    rec = fn({"t": 10.0})
    assert rec["kind"] == "CONTRACT_PRICE_FORECAST" and "probability" not in rec
    assert rec["steps"] == 5 and rec["abstain"] is False


def test_end_to_end_shadow_log_has_no_orders_or_alerts(tmp_path):
    fn = PS.make_tick_fn([], "KXBTC15M-T", fake_forecaster, horizon_s=5.0, length=8,
                         model_digest="d" * 64, snapshot_fn=fake_snapshot)
    log = tmp_path / "shadow.jsonl"
    res = SH.run_shadow([{"t": 10.0}, {"t": 11.0}], {"tirex_price": fn}, log)
    assert res["orders"] == 0 and res["alerts"] == 0 and res["records"] == 2
    rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert all(r["output"]["research_only"] is True and r["output"]["alert"] is False for r in rows)
