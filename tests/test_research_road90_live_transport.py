"""Live transport (90210) with a STUBBED API: logs each attempt, raises on failure, never prints the token."""
import json
import pytest
import research_road90_live_transport as LT
import research_road90_delivery as D


def test_send_logs_success_and_returns_ok(tmp_path):
    calls = []
    def fake(token, method, params):
        calls.append((method, params["text"]))
        return {"message_id": 99}
    tr = LT.LiveTelegramTransport({"bot_token": "T", "chat_id": 1}, log=tmp_path / "l.jsonl", call=fake)
    assert tr.send("hello") == "ok"
    assert calls == [("sendMessage", "hello")]
    rec = json.loads((tmp_path / "l.jsonl").read_text().splitlines()[0])
    assert rec["ok"] is True and rec["message_id"] == 99 and "T" not in json.dumps(rec)


def test_failure_is_logged_and_becomes_a_pipeline_failure(tmp_path):
    def boom(token, method, params):
        raise TS.ConfigError("network error")
    tr = LT.LiveTelegramTransport({"bot_token": "T", "chat_id": 1}, log=tmp_path / "l.jsonl", call=boom)
    p = D.Pipeline(tr, clock=lambda: 100.0)
    rec = {"kind": "SCALP_CALL", "market_ticker": "K", "side": "yes", "decision_t": 99.0, "horizon_s": 15,
           "probability": 0.5, "research_only": True, "alert": False, "order": False}
    assert p.deliver(rec) == {"status": "suppressed", "reason": "validation_gate_closed"}   # gate stays closed
    assert p.deliver({**rec, "kind": "SCALP_CALL", "predictive_enabled": None}) is not None
    with pytest.raises(RuntimeError):
        tr.send("x")
    assert json.loads((tmp_path / "l.jsonl").read_text().splitlines()[-1])["ok"] is False
