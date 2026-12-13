import hashlib
import json
from dataclasses import asdict, replace

import pytest

import research_road90_btc_context as c
from research_sledgehammer_cohort import Registry


def trades():
    return [c.Trade(str(t), t, t + .25, 50_000 + t, 1., "buy" if t > 70 else "sell")
            for t in range(1, 111)]


def test_flow_uses_actual_receipts_no_future_or_window_crossing():
    records = trades()
    covered = [c.Interval(1, 110)]
    flow = c.SpotFlow(records, covered)
    early = c.SpotFlow(records[:80], covered)
    assert flow.features(80.3, "UP") == early.features(80.3, "UP")
    assert flow.features(80.3, "UP")[:4] == tuple(-x for x in flow.features(80.3, "DOWN")[:4])
    assert flow.features(50, "UP") is None
    broken = c.SpotFlow(records, [c.Interval(1, 45), c.Interval(50, 110)])
    assert broken.features(80.3, "UP") is None


def test_tape_rejects_duplicate_ids_late_and_nonsensical_receipts():
    records = trades()
    for invalid in (records + [records[-1]], [replace(records[0], received_at=0.)],
                    [replace(records[0], aggressor="bid_wall")]):
        with pytest.raises(ValueError, match="invalid spot trade"):
            c.SpotFlow(invalid, [c.Interval(0, 150)])


def test_pinned_packet_refuses_exchange_only_clock(tmp_path):
    p = Registry("a" * 64, {"fit": (0, 150)}, 100)
    payload = b"".join(json.dumps(asdict(t)).encode() + b"\n" for t in trades())
    (tmp_path / "trades.jsonl").write_bytes(payload)
    contract = {"schema": "road90-spot-receipts/1", "registry_sha256": p.digest, "phase": "fit", "span": [0, 150],
                "source": "binance", "symbol": "BTCUSDT", "clock": "exchange_event",
                "aggressor": "verified_executed_side", "continuous_intervals": [[0, 150]],
                "trades_sha256": hashlib.sha256(payload).hexdigest(), "rows": 110}
    def publish():
        raw = json.dumps(contract).encode()
        (tmp_path / "manifest.json").write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="receipt clock"):
        c.load_phase(tmp_path, publish(), p, "fit")
    contract["clock"] = "actual_local_receipt"
    assert c.load_phase(tmp_path, publish(), p, "fit").features(85, "UP") is not None
