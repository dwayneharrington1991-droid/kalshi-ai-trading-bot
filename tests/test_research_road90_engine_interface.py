"""Software tests for the engine output interface. Synthetic records only; no predictions."""
import pytest
import research_road90_engine_interface as I

D = "a" * 64
BASE = dict(engine_id="C", engine_version="0.1.0", model_digest=D, market_ticker="KXBTC15M-X", side="yes",
            decision_t=1000.0, emitted_at=1000.5, input_receipts={"book": 999.8}, horizon_s=180, probability=0.4)


def test_valid_record_passes_and_digest_is_stable():
    a = I.make(**BASE)
    b = I.make(**BASE)
    assert a.digest() == b.digest()
    assert len(a.digest()) == 64


def test_digest_changes_when_content_changes():
    a = I.make(**BASE)
    b = I.make(**{**BASE, "probability": 0.41})
    assert a.digest() != b.digest()


@pytest.mark.parametrize("override,msg", [
    ({"engine_id": "Z"}, "unknown engine_id"),
    ({"engine_version": " "}, "engine_version"),
    ({"model_digest": "ABC"}, "model_digest"),
    ({"side": "up"}, "side"),
    ({"probability": 1.2}, "probability must be in"),
    ({"probability": -0.1}, "probability must be in"),
    ({"emitted_at": 999.0}, "emitted_at is before decision_t"),
    ({"input_receipts": {"book": 1001.0}}, "lookahead"),
])
def test_refuses_invalid_records(override, msg):
    with pytest.raises(I.InterfaceError, match=msg):
        I.make(**{**BASE, **override})


def test_abstention_needs_reason_and_no_probability():
    with pytest.raises(I.InterfaceError, match="requires abstain_reason"):
        I.make(**{**BASE, "probability": None, "abstain": True, "abstain_reason": None})
    with pytest.raises(I.InterfaceError, match="cannot carry a probability"):
        I.make(**{**BASE, "abstain": True, "abstain_reason": "stale"})
    ok = I.make(**{**BASE, "probability": None, "abstain": True, "abstain_reason": "stale_inputs"})
    assert ok.abstain and ok.probability is None


def test_non_abstaining_output_requires_probability():
    with pytest.raises(I.InterfaceError, match="requires a probability"):
        I.make(**{**BASE, "probability": None})


def test_master_is_a_valid_engine_id():
    assert I.make(**{**BASE, "engine_id": "MASTER"}).engine_id == "MASTER"


@pytest.mark.parametrize("patch, error", [
    ({"decision_t": float("nan")}, "clocks"),
    ({"emitted_at": float("inf")}, "clocks"),
    ({"input_receipts": {"book": float("nan")}}, "input receipt"),
    ({"input_receipts": {"book": True}}, "input receipt"),
    ({"input_receipts": None}, "mapping"),
    ({"model_digest": D + "\n"}, "model_digest"),
    ({"horizon_s": True}, "horizon"),
    ({"probability": True}, "probability"),
])
def test_rejects_noncanonical_evidence(patch, error):
    with pytest.raises(I.InterfaceError, match=error):
        I.make(**{**BASE, **patch})


def test_engine_output_detaches_and_freezes_receipts():
    original = {"book": 999.8}
    out = I.make(**{**BASE, "input_receipts": original})
    digest = out.digest()
    original["book"] = 2000
    assert out.digest() == digest and out.input_receipts["book"] == 999.8
    with pytest.raises(TypeError):
        out.input_receipts["book"] = 2000
