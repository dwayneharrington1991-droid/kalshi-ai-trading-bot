"""Ledger tests: no look-ahead, one outcome per prediction, outcome after decision, append-only."""
import json
import pytest
import research_road90_ledger as L

D = "d" * 64


def _pred(path, **kw):
    base = dict(engine="F", market_ticker="KXBTC15M-T", side="yes", decision_t=100.0, emitted_at=99.5,
                probability=0.4, model_digest=D, horizon_s=10)
    base.update(kw)
    return L.record_prediction(path, **base)


def test_prediction_is_recorded_and_joined_with_no_outcome_yet(tmp_path):
    p = tmp_path / "l.jsonl"
    pid = _pred(p)
    rows = L.joined(p)
    assert rows[0]["id"] == pid and rows[0]["outcome"] is None


def test_emitted_after_decision_is_refused(tmp_path):
    with pytest.raises(L.LedgerRefused):
        _pred(tmp_path / "l.jsonl", emitted_at=101.0)


def test_probability_without_digest_is_refused(tmp_path):
    with pytest.raises(L.LedgerRefused):
        _pred(tmp_path / "l.jsonl", model_digest=None)


def test_outcome_attaches_once_and_only_after_decision(tmp_path):
    p = tmp_path / "l.jsonl"
    pid = _pred(p)
    with pytest.raises(L.LedgerRefused):
        L.record_outcome(p, prediction_id=pid, outcome_t=100.0, outcome="reversal")
    L.record_outcome(p, prediction_id=pid, outcome_t=110.0, outcome="reversal")
    with pytest.raises(L.LedgerRefused):
        L.record_outcome(p, prediction_id=pid, outcome_t=111.0, outcome="none")
    assert L.joined(p)[0]["outcome"] == "reversal"


def test_outcome_for_unknown_id_is_refused(tmp_path):
    with pytest.raises(L.LedgerRefused):
        L.record_outcome(tmp_path / "l.jsonl", prediction_id="nope", outcome_t=10.0, outcome="x")


def test_history_is_append_only(tmp_path):
    p = tmp_path / "l.jsonl"
    pid = _pred(p)
    before = p.read_text(encoding="utf-8")
    L.record_outcome(p, prediction_id=pid, outcome_t=110.0, outcome="none")
    after = p.read_text(encoding="utf-8")
    assert after.startswith(before)
    for line in after.splitlines():
        json.loads(line)
