"""Disk-floor stop in the recorder, and the dry-run SCALP CALL / SELL WATCH formatter.
Synthetic data only; the formatter never sends anything."""
import asyncio, gzip, json, time
import pytest
import research_road90_ws_recorder as r
import research_road90_alerts as a


class ScriptedWS:
    async def send(self, s):
        pass

    async def recv(self):
        await asyncio.sleep(10)


def test_low_disk_stops_recording_and_writes_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "open_market_tickers", lambda limit=50: [])
    monkeypatch.setattr(r, "disk_ok", lambda path: False)
    writer = r.Writer(tmp_path)

    async def run():
        await r.session(ScriptedWS(), writer, set(), r.SequenceTracker(), time.time() + 30, tmp_path / "STOP")

    with pytest.raises(SystemExit, match="free-disk floor"):
        asyncio.run(run())
    writer.close()
    recs = [json.loads(l) for l in gzip.open(next(tmp_path.glob("ws_*.jsonl.gz")), "rt")]
    assert any(x.get("reason") == "low_disk" for x in recs)


def test_scalp_call_format_is_dynamic_and_labels_testing():
    msg = a.scalp_call(time_label="20:40 MST", side="UP", entry=0.36, target=0.66, probability=None,
                       window=("3", "5"), fee_cents_round_trip=4)
    assert msg.startswith("SCALP CALL — TESTING")
    assert "Buy-in: 36¢" in msg and "Exit target: 66¢" in msg
    assert "+30¢" in msg or "+26¢" in msg or "+30" in msg
    assert "probability" not in msg.lower()  # never shown as confidence without a calibrated value


def test_formatter_refuses_missing_inputs():
    with pytest.raises(ValueError):
        a.scalp_call(time_label="x", side="UP", entry=None, target=0.66, probability=None,
                     window=("3", "5"), fee_cents_round_trip=4)


def test_sell_watch_reports_status_and_net():
    msg = a.sell_watch(time_label="20:44 MST", side="DOWN", entry=0.40, current_bid=0.68,
                       status="Target zone reached", fee_cents_round_trip=4)
    assert msg.startswith("SELL WATCH — TESTING")
    assert "Original entry: 40¢" in msg and "Current executable bid: 68¢" in msg
    assert "Target zone reached" in msg
