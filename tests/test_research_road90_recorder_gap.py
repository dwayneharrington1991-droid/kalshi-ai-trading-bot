"""Gap path of the recorder session: a sequence gap must invalidate and force a reconnect (fresh snapshots),
never continue silently. Synthetic messages only."""
import asyncio, json, tempfile, gzip
from pathlib import Path
import pytest
import research_road90_ws_recorder as r
from research_road90_local_resources import requires_heartbeat


class ScriptedWS:
    def __init__(self, messages):
        self._messages = list(messages)
        self.sent = []

    async def send(self, s):
        self.sent.append(s)

    async def recv(self):
        if not self._messages:
            await asyncio.sleep(10)  # keep the session open until the deadline in the test
        return json.dumps(self._messages.pop(0))


def _delta(seq):
    return {"type": "orderbook_delta", "sid": 1, "seq": seq, "msg": {"market_ticker": "T", "side": "yes",
                                                                    "price_dollars": "0.40", "delta_fp": "1"}}


@requires_heartbeat
def test_sequence_gap_forces_reconnect_and_writes_invalidation(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "open_market_tickers", lambda limit=50: [])  # no discovery side effects
    writer = r.Writer(tmp_path)
    ws = ScriptedWS([_delta(1), _delta(2), _delta(5)])  # seq 3 and 4 missing
    tracker = r.SequenceTracker()

    async def run():
        import time
        await r.session(ws, writer, set(), tracker, time.time() + 30, tmp_path / "STOP")

    with pytest.raises(r.ReconnectRequired, match="gap"):
        asyncio.run(run())
    writer.close()
    recs = [json.loads(l) for l in gzip.open(next(tmp_path.glob("ws_*.jsonl.gz")), "rt")]
    types = [x["type"] for x in recs]
    assert "gap_invalidated" in types
    assert tracker.gaps == 1


@requires_heartbeat
def test_no_gap_keeps_session_running_until_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(r, "open_market_tickers", lambda limit=50: [])
    writer = r.Writer(tmp_path)
    ws = ScriptedWS([_delta(1), _delta(2), _delta(3)])
    import time

    async def run():
        await r.session(ws, writer, set(), r.SequenceTracker(), time.time() + 3, tmp_path / "STOP")

    asyncio.run(run())  # returns at the deadline with no exception
    writer.close()
