"""Software-correctness tests for the before-and-after generator. Synthetic fixtures only; no market data."""
import ast
import json
from pathlib import Path

import pytest
import research_road90_before_after as BA
import research_road90_ledger as L

SRC = Path(BA.__file__).read_text(encoding="utf-8")


def _pred(path, model, t, side="yes", target=0.65):
    return L.record_prediction(path, dict(market="M1", side=side, decision_t=t, horizon_s=180, entry_ask=0.40,
                                          target=target, model_id=model, probability=0.5))


def _out(path, rec, status):
    return L.record_outcome(path, rec["sha256"], {"status": status, "observed_through": rec["decision_t"] + 200})


def test_generator_imports_only_ledger_and_stdlib():
    imported = set()
    for node in ast.walk(ast.parse(SRC)):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    forbidden = {"research_road90_dev_bid", "research_road90_baseline", "research_road90_dataset", "research_road90_book"}
    assert not (imported & forbidden)


def test_pairs_only_on_identical_keys(tmp_path):
    p = tmp_path / "l.jsonl"
    _pred(p, "before", 100.0)
    _pred(p, "after", 100.0)
    _pred(p, "after", 200.0)          # no matching before-decision: must not pair
    res = BA.build(p, [dict(name="x", before_model_id="before", after_model_id="after")])
    row = res["rows"][0]
    assert row["matched_keys"] == 1 and row["pairs"] == 1
    assert row["verdict"] == "INSUFFICIENT"


def test_unresolved_stays_in_denominator(tmp_path):
    p = tmp_path / "l.jsonl"
    b1 = _pred(p, "before", 100.0)
    a1 = _pred(p, "after", 100.0)
    _out(p, b1, "hit")
    # after prediction left unresolved: it stays in the after denominator
    res = BA.build(p, [dict(name="x", before_model_id="before", after_model_id="after")])
    row = res["rows"][0]
    assert row["before_n"] == 1 and row["after_n"] == 1
    assert row["before_hit_rate"] == 1.0 and row["after_hit_rate"] == 0.0
    assert row["status_counts"]["after"]["unresolved"] == 1


def test_insufficient_gives_no_difference(tmp_path):
    p = tmp_path / "l.jsonl"
    for t in range(5):
        _pred(p, "before", 100.0 + t)
        _pred(p, "after", 100.0 + t)
    row = BA.build(p, [dict(name="x", before_model_id="before", after_model_id="after")])["rows"][0]
    assert row["verdict"] == "INSUFFICIENT" and row["difference_after_minus_before"] is None


def test_refuses_tampered_ledger(tmp_path):
    p = tmp_path / "l.jsonl"
    _pred(p, "before", 100.0)
    text = p.read_text(encoding="utf-8").replace('"probability": 0.5', '"probability": 0.9')
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="verification"):
        BA.build(p, [dict(name="x", before_model_id="before", after_model_id="after")])


def test_baseline_definition_validation(tmp_path):
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"name": "x", "before_model_id": "a"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="after_model_id"):
        BA.load_baselines(f)


def test_empty_ledger_reports_zero_not_error(tmp_path):
    res = BA.build(tmp_path / "missing.jsonl", [dict(name="x", before_model_id="a", after_model_id="b")])
    assert res["predictions"] == 0 and res["rows"][0]["verdict"] == "INSUFFICIENT"
