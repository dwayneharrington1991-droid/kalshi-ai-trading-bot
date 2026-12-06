from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from research_causal_pressure import CausalPressure  # noqa: E402


def test_receipt_windows_do_not_use_postcutoff_activity_or_infer_executed_flow_from_books():
    flow = [{"venue": "coinbase", "ts": sec, "segment": 1,
             "buy_btc": 1. if sec >= 15 else 0., "sell_btc": 0. if sec >= 15 else 1.}
            for sec in range(31)]
    book = [{"venue": "coinbase", "ts": sec, "received_at": sec, "status": "LIVE", "mid": mid,
             "displayed_bid_btc": 3., "displayed_ask_btc": 1.} for sec, mid in [(15, 100.), (30, 99.)]]
    a = CausalPressure(flow, book).at(30, "UP")
    flow[-1]["buy_btc"] = 500.
    assert CausalPressure(flow, book).at(30, "UP") == a
    assert a["coinbase_pressure_acceleration"] == 2.
    assert a["coinbase_executed_move_disagreement"] == 1.
    assert "kraken_executed_net_btc" not in a


def test_missing_or_reconnected_flow_and_observed_zero_are_distinct():
    flow = [{"venue": "kraken", "ts": s, "segment": 1, "buy_btc": 0., "sell_btc": 0.} for s in range(30)]
    zero = CausalPressure(flow, []).at(30, "UP")
    assert zero["kraken_executed_volume_btc"] == 0.
    assert "kraken_pressure_acceleration" not in zero
    flow[-1]["segment"] = 2
    assert CausalPressure(flow, []).at(30, "UP") == {}
    with pytest.raises(ValueError, match="duplicate"):
        CausalPressure(flow + flow[-1:], [])
