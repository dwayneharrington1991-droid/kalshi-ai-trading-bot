"""Operational tests with a MOCK transport: routing, formatting, deduplication, stale suppression, latency."""
import pytest
import research_road90_delivery as D


def rec(kind="SCALP_CALL", t=1000.0, side="yes", p=0.31, ticker="KXBTC15M-T"):
    return {"research_only": True, "alert": False, "order": False, "kind": kind, "market_ticker": ticker,
            "side": side, "decision_t": t, "probability": p, "horizon_s": 180}


def pipe(now=1000.0, fail=0):
    tr = D.MockTransport(fail_next=fail)
    clock = {"t": now}
    # mechanics tests exercise delivery with the predictive gate explicitly OPEN; the default is closed (tested below)
    return D.Pipeline(tr, lambda: clock["t"], predictive_enabled=True), tr, clock


def test_routing_refuses_unknown_kinds_and_non_research_flags():
    p, tr, _ = pipe()
    assert p.deliver(rec(kind="BUY"))["reason"] == "unrouted_kind"
    bad = rec(); bad["alert"] = True
    assert p.deliver(bad)["reason"].startswith("flag")
    assert tr.sent == []


def test_formatting_carries_research_label_and_no_trade_wording():
    p, tr, _ = pipe()
    p.deliver(rec())
    text = tr.sent[0]
    assert text.startswith(D.LABEL)
    assert "p=31.0%" in text and "h=180s" in text
    assert len(text.splitlines()) == 3 and text.splitlines()[2] == "validation: NOT VALIDATED"
    for trade_word in ("BUY NOW", "SELL NOW", "place", "order"):
        assert trade_word not in text


def test_formatting_without_probability_says_n_a():
    assert "research_probability=n/a" in D.Pipeline.format(rec(p=None))


def test_duplicate_is_sent_once():
    p, tr, _ = pipe()
    assert p.deliver(rec())["status"] == "sent"
    assert p.deliver(rec())["status"] == "suppressed"
    assert len(tr.sent) == 1


def test_different_side_or_market_is_not_a_duplicate():
    p, tr, _ = pipe()
    p.deliver(rec(side="yes")); p.deliver(rec(side="no")); p.deliver(rec(ticker="KXBTC15M-U"))
    assert len(tr.sent) == 3


def test_stale_record_is_suppressed_not_sent():
    p, tr, _ = pipe(now=1000.0 + D.MAX_AGE_S["SCALP_CALL"] + 1)
    assert p.deliver(rec())["reason"] == "stale"
    assert tr.sent == []


def test_failed_delivery_does_not_consume_the_dedup_key():
    p, tr, _ = pipe(fail=1)
    assert p.deliver(rec())["status"] == "failed"
    assert p.deliver(rec())["status"] == "sent"      # retry allowed
    assert len(tr.sent) == 1


def test_latency_is_send_time_minus_decision_time():
    p, _, clock = pipe(now=1003.5)
    res = p.deliver(rec(t=1000.0))
    assert res == {"status": "sent", "latency_s": 3.5}
    assert p.latencies == [3.5]


@pytest.mark.parametrize("kind", list(D.MAX_AGE_S))
def test_each_kind_respects_its_own_max_age(kind):
    p, tr, _ = pipe(now=1000.0 + D.MAX_AGE_S[kind])
    assert p.deliver(rec(kind=kind))["status"] == "sent"
    p2, tr2, _ = pipe(now=1000.0 + D.MAX_AGE_S[kind] + 0.01)
    assert p2.deliver(rec(kind=kind))["reason"] == "stale"


def test_predictive_gate_is_closed_by_default():
    tr = D.MockTransport()
    p = D.Pipeline(tr, lambda: 1000.0)
    for kind in ("SCALP_CALL", "SELL_WATCH", "FLIP_WARNING"):
        assert p.deliver(rec(kind=kind))["reason"] == "validation_gate_closed"
    assert tr.sent == []


def test_gate_does_not_block_nonpredictive_research_label_path():
    # the system connection test is sent by the setup script, not through the predictive pipeline; the gate only
    # covers SCALP_CALL / SELL_WATCH / FLIP_WARNING
    assert D.PREDICTIVE_KINDS == {"SCALP_CALL", "SELL_WATCH", "FLIP_WARNING"}
