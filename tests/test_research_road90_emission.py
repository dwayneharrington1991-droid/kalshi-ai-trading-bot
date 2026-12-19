"""Tests for the immediate emission path against a MOCK transport. No network, no scheduler, no real channel."""
import ast
from pathlib import Path

import research_road90_delivery as DL
import research_road90_emission as EM
import research_road90_reversal_detector as D

SRC = Path(EM.__file__).read_text(encoding="utf-8")


class CountingTransport(DL.MockTransport):
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail
        self.calls = 0

    def send(self, text):
        self.calls += 1
        if self.fail:
            raise RuntimeError("mock transport down")
        return super().send(text)


def _mock_pipe(transport, clock):
    """Pipeline with an explicit, isolated MOCK qualification fixture (90271).

    The predictive gate is opened ONLY here, inside tests, around a mock transport. Production
    constructs Pipeline with predictive_enabled=False, so no live predictive channel opens.
    """
    return DL.Pipeline(transport, clock=clock, predictive_enabled=True)


def _ctx(t=1000.0, **kw):
    base = dict(market_ticker="KXBTC15M-TEST", side="YES", decision_t=t, current_price=0.42,
                executable_size=35, reversal_condition="fractional-cent reversal after momentum fade")
    base.update(kw)
    return base


def _fired(window=60):
    return {"fired": True, "side": "UP", "window_s": window, "reasons": []}


def test_detection_sends_in_the_same_call_with_no_scheduling():
    tr = CountingTransport()
    p = _mock_pipe(tr, clock=lambda: 1000.5)
    r = EM.on_detection(_fired(), _ctx(), p)
    assert r["status"] == "sent" and r["sent"] is True
    assert tr.calls == 1                      # sent synchronously, before on_detection returned
    assert "FLIP WARNING 60s" in r["text"] and DL.LABEL in r["text"]


def test_no_detection_sends_nothing():
    tr = CountingTransport()
    r = EM.on_detection({"fired": False, "window_s": 60, "reasons": ["move"]}, _ctx(), _mock_pipe(tr, lambda: 1000.0))
    assert r["status"] == "not_fired" and tr.calls == 0


def test_missing_schema_field_refuses_without_sending():
    tr = CountingTransport()
    r = EM.on_detection(_fired(), _ctx(executable_size=None), _mock_pipe(tr, lambda: 1000.0))
    assert r["status"] == "refused" and tr.calls == 0


def test_missing_market_or_decision_time_refuses_without_sending():
    tr = CountingTransport()
    r = EM.on_detection(_fired(), _ctx(market_ticker=None), _mock_pipe(tr, lambda: 1000.0))
    assert r["status"] == "refused" and tr.calls == 0


def test_second_identical_detection_in_the_same_bucket_is_suppressed():
    tr = CountingTransport()
    p = _mock_pipe(tr, clock=lambda: 1000.5)
    EM.on_detection(_fired(), _ctx(), p)
    r = EM.on_detection(_fired(), _ctx(), p)
    assert r["status"] == "suppressed" and r["reason"] == "duplicate" and tr.calls == 1


def test_failed_transport_is_reported_and_retry_can_still_deliver():
    tr = CountingTransport(fail=True)
    p = _mock_pipe(tr, clock=lambda: 1000.5)
    r = EM.on_detection(_fired(), _ctx(), p)
    assert r["status"] == "failed"
    tr.fail = False
    r2 = EM.on_detection(_fired(), _ctx(), p)
    assert r2["status"] == "sent"


def test_stale_detection_is_suppressed_by_the_pipeline_age_limit():
    tr = CountingTransport()
    r = EM.on_detection(_fired(), _ctx(t=1000.0), _mock_pipe(tr, clock=lambda: 1000.0 + DL.MAX_AGE_S["FLIP_WARNING"] + 1))
    assert r["status"] == "suppressed" and r["reason"] == "stale" and tr.calls == 0


def test_emission_module_imports_no_scheduler_or_scanner():
    names = set()
    for node in ast.walk(ast.parse(SRC)):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    banned = ("sched", "threading", "asyncio", "candle", "scalp", "smart_scalp", "position", "signals")
    assert not any(b in n for n in names for b in banned)


def test_real_detector_output_drives_emission(tmp_path):
    close = 1000.0
    asks = [0.40] * 285 + [0.41 + 0.005 * i for i in range(15)]
    s = {"times": [close - 300 + i for i in range(300)], "ask": asks, "depth": [50.0] * 300}
    det = D.detect(s, t=close - 1, close_t=close, window_s=60, side="UP")
    assert det["fired"]
    tr = CountingTransport()
    r = EM.on_detection(det, _ctx(t=close - 1, decision_t=close - 1), _mock_pipe(tr, clock=lambda: close - 0.5))
    assert r["status"] == "sent" and tr.calls == 1
