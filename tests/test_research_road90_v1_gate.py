"""V1 candidates through the gated pipeline (90208): predictive delivery stays closed; nothing reaches the transport."""
import research_road90_delivery as D
import research_road90_v1_gate as G


def test_v1_candidate_is_suppressed_by_the_closed_gate_and_never_reaches_transport():
    tr = D.MockTransport()
    p = D.Pipeline(tr, clock=lambda: 100.0)           # predictive_enabled defaults to False
    res = G.route(p, "KX-1", 99.5, {"side": "no", "entry_ask_c": 4.0, "target_c": 7.0})
    assert res == {"status": "suppressed", "reason": "validation_gate_closed"}
    assert tr.sent == []


def test_gate_refuses_a_record_that_is_not_research_only():
    tr = D.MockTransport()
    p = D.Pipeline(tr, clock=lambda: 100.0)
    rec = G.to_delivery_record("KX-1", 99.5, {"side": "no", "entry_ask_c": 4.0, "target_c": 7.0})
    rec["alert"] = True
    assert p.deliver(rec)["status"] == "refused" and tr.sent == []
