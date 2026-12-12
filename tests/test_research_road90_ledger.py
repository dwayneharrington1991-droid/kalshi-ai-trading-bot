"""Software-correctness tests for the outcome ledger. Synthetic records only; never market predictions."""
import json
import pytest
import research_road90_ledger as L


def _pred(path, **kw):
    base = dict(market="T", side="yes", decision_t=100.0, horizon_s=180, entry_ask=0.40, target=0.65,
                model_id="test-fixture", probability=0.5)
    base.update(kw)
    return L.record_prediction(path, base)


def test_fee_formula_matches_repo_rule():
    assert L.fee_cents(0.40) == 2     # ceil(0.07*0.40*0.60*100)=ceil(1.68)=2
    assert L.fee_cents(0.65) == 2     # ceil(0.07*0.65*0.35*100)=ceil(1.5925)=2


def test_outcome_refused_before_horizon_elapses(tmp_path):
    p = tmp_path / "l.jsonl"
    rec = _pred(p)
    with pytest.raises(ValueError, match="horizon has not elapsed"):
        L.record_outcome(p, rec["sha256"], {"status": "missed", "observed_through": 200.0})


def test_outcome_after_horizon_and_append_only(tmp_path):
    p = tmp_path / "l.jsonl"
    rec = _pred(p)
    L.record_outcome(p, rec["sha256"], {"status": "missed", "observed_through": 300.0,
                                       "exit_bid_at_horizon": 0.45})
    with pytest.raises(ValueError, match="append-only"):
        L.record_outcome(p, rec["sha256"], {"status": "hit", "observed_through": 300.0, "hit_at": 150.0})


def test_digest_detects_tampering(tmp_path):
    p = tmp_path / "l.jsonl"
    _pred(p)
    ok, _ = L.verify(p)
    assert ok
    lines = p.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0]); rec["entry_ask"] = 0.10
    p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    ok, problems = L.verify(p)
    assert not ok and problems


def test_missing_fields_rejected(tmp_path):
    with pytest.raises(ValueError):
        L.record_prediction(tmp_path / "l.jsonl", {"market": "T", "side": "yes", "decision_t": 1.0})


def test_unresolved_stays_in_denominator(tmp_path):
    p = tmp_path / "l.jsonl"
    a = _pred(p, decision_t=100.0)
    b = _pred(p, decision_t=200.0)
    L.record_outcome(p, a["sha256"], {"status": "hit", "hit_at": 130.0, "observed_through": 300.0})
    L.record_outcome(p, b["sha256"], {"status": "unresolved", "observed_through": 400.0})
    s = L.scoreboard(p)
    assert s["predictions"] == 2 and s["hit"] == 1 and s["unresolved"] == 1
    assert s["hit_rate_over_all_predictions"] == 0.5
