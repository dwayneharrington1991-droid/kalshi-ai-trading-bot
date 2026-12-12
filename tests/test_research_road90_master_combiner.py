"""MASTER causal combiner: causality, matching, staleness, disagreement, coverage, weighting. Real rows at the end."""
import pytest
import research_road90_engine_interface as I
import research_road90_master_combiner as C
import research_road90_master_adapter as M

W = {"A": 1.0, "B": 1.0}
DT = 1000.0


def out(eng, p, receipt=DT - 0.5, side="yes", horizon=300, ticker="KXBTC15M-T", abstain=False, reason=None):
    kw = dict(engine_id=eng, engine_version="t", model_digest="a" * 64, market_ticker=ticker, side=side,
              decision_t=DT, emitted_at=DT, input_receipts={"row": receipt}, horizon_s=horizon)
    if abstain:
        return I.make(**kw, probability=None, abstain=True, abstain_reason=reason or "x")
    return I.make(**kw, probability=p)


def test_combines_fresh_matched_inputs_in_logit_space():
    res = C.combine([out("A", 0.6), out("B", 0.62)], DT, W, DT)
    assert res.abstain is False and 0.6 < res.probability < 0.62
    res.validate()
    assert res.model_digest == C.params_digest(W) and res.engine_id == "MASTER"


def test_lookahead_is_refused():
    with pytest.raises(I.InterfaceError, match="lookahead"):
        C.combine([out("A", 0.6, receipt=DT + 1), out("B", 0.6)], DT, W, DT)


def test_mixed_side_or_horizon_is_refused():
    with pytest.raises(I.InterfaceError, match="mixed"):
        C.combine([out("A", 0.6, side="yes"), out("B", 0.6, side="no")], DT, W, DT)
    with pytest.raises(I.InterfaceError, match="mixed"):
        C.combine([out("A", 0.6, horizon=120), out("B", 0.6, horizon=300)], DT, W, DT)


def test_stale_input_is_dropped_not_extrapolated():
    res = C.combine([out("A", 0.6), out("B", 0.9, receipt=DT - 10)], DT, W, DT)
    assert res.abstain and res.abstain_reason == "insufficient_fresh_inputs"


def test_disagreement_abstains():
    res = C.combine([out("A", 0.30), out("B", 0.70)], DT, W, DT)
    assert res.abstain and res.abstain_reason == "engines_disagree"


def test_coverage_abstains_with_one_fresh_input():
    res = C.combine([out("A", 0.6), out("B", 0.0, abstain=True, reason="stale_quote")], DT, W, DT)
    assert res.abstain and res.abstain_reason == "insufficient_fresh_inputs"


def test_weights_are_fixed_and_zero_weight_is_ignored():
    res = C.combine([out("A", 0.6), out("B", 0.62)], DT, {"A": 1.0, "B": 0.0}, DT)
    assert res.abstain   # only A remains -> coverage abstention
    res2 = C.combine([out("A", 0.6), out("B", 0.62)], DT, {"A": 3.0, "B": 1.0}, DT)
    import math
    z = (3 * math.log(0.6 / 0.4) + math.log(0.62 / 0.38)) / 4
    assert abs(res2.probability - 1 / (1 + math.exp(-z))) < 1e-12


@pytest.mark.skipif(not M.HANDOFF.exists(), reason="recorded master_shadow file not present")
def test_combines_real_recorded_rows_without_lookahead():
    recs, _ = M.run(limit=300)
    by_key = {}
    for r in recs:
        by_key.setdefault((r.market_ticker, r.side, r.decision_t, r.horizon_s), []).append(r)
    combined = 0
    for key, group in by_key.items():
        res = C.combine(group, key[2], W, key[2])
        res.validate()
        assert all(v <= key[2] for v in res.input_receipts.values())
        combined += 0 if res.abstain else 1
    assert len(by_key) > 0
    assert combined > 0, "expected at least one combined probability on real rows"
