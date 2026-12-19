import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "research_road90_trades.py"
spec = importlib.util.spec_from_file_location("tr", SCRIPT)
tr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tr)


def _t(ts, side, count):
    return {"received_at": ts, "taker_side": side, "count": count, "trade_id": f"{ts}{side}"}


def test_window_is_causal_and_signed():
    trades = [_t(10, "yes", 3), _t(20, "no", 1), _t(30, "yes", 5), _t(45, "yes", 100)]
    assert tr.cvd_window(trades, t=30, window_s=25, coverage_start=0) == 3 - 1 + 5  # (5, 30]
    assert tr.cvd_window(trades, t=30, window_s=10, coverage_start=0) == 5          # (20, 30]


def test_future_trades_are_excluded():
    trades = [_t(40, "yes", 7)]
    assert tr.cvd_window(trades, t=30, window_s=60, coverage_start=-100) == 0.0


def test_incomplete_coverage_is_missing_not_zero():
    assert tr.cvd_window([], t=30, window_s=60, coverage_start=20) is None
    assert tr.cvd_window([], t=30, window_s=60, coverage_start=-100) == 0.0  # genuine zero when covered
