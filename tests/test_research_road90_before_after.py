"""Software-correctness tests for the before-and-after generator. Synthetic fixtures only; no market data."""
import ast
import hashlib
import json
from pathlib import Path

import pytest
import research_road90_before_after as BA

SRC = Path(BA.__file__).read_text(encoding="utf-8")


def _append(path, record):
    digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode("utf-8")).hexdigest()
    record = {**record, "sha256": digest}
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def _pred(path, model, t, side="yes", target=0.65, entry_ask=0.40, probability=0.5):
    return _append(path, dict(kind="prediction", market="M1", side=side, decision_t=t, horizon_s=180,
                             entry_ask=entry_ask, target=target, model_id=model, probability=probability))


def _out(path, rec, status, seconds=200):
    return _append(path, dict(kind="outcome", prediction_sha256=rec["sha256"], status=status,
                              observed_through=rec["decision_t"] + seconds))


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


def test_distinct_executable_entry_prices_cannot_pair(tmp_path):
    path = tmp_path / "legacy.jsonl"
    _pred(path, "before", 100.)
    _pred(path, "after", 100., entry_ask=.41)
    row = BA.build(path, [dict(name="x", before_model_id="before", after_model_id="after")])["rows"][0]
    assert row["pairs"] == row["before_n"] == row["after_n"] == 0


def test_ambiguous_same_model_opportunity_is_rejected(tmp_path):
    path = tmp_path / "legacy.jsonl"
    _pred(path, "before", 100.)
    _pred(path, "before", 100., probability=.6)
    _pred(path, "after", 100.)
    with pytest.raises(ValueError, match="ambiguous"):
        BA.build(path, [dict(name="x", before_model_id="before", after_model_id="after")])


def test_digest_alone_does_not_validate_a_premature_outcome(tmp_path):
    path = tmp_path / "legacy.jsonl"
    _out(path, _pred(path, "before", 100.), "hit", seconds=179)
    with pytest.raises(ValueError, match="horizon"):
        BA.build(path, [])


def test_current_writer_records_can_be_verified_and_paired(tmp_path):
    import research_road90_ledger as ledger

    path = tmp_path / "v2.jsonl"
    fields = dict(market="M1", side="yes", decision_t=100., horizon_s=180,
                  entry_ask=.40, target=.65, probability=.60)
    first = ledger.record_prediction(path, {**fields, "model_id": "before"})
    ledger.record_prediction(path, {**fields, "model_id": "after"})
    ledger.record_outcome(path, first["sha256"], {"status": "hit", "observed_through": 280.})
    row = BA.build(path, [dict(name="x", before_model_id="before", after_model_id="after")])["rows"][0]
    assert row["pairs"] == 1
    assert row["status_counts"]["before"]["hit"] == row["status_counts"]["after"]["unresolved"] == 1


def test_current_report_does_not_match_incompatible_protocol_targets(tmp_path):
    import research_road90_ledger as ledger

    path = tmp_path / "scoped.jsonl"
    fields = dict(market="M1", side="yes", decision_t=100., horizon_s=180,
                  entry_ask=.40, target=.65, probability=.60, protocol_sha256="a" * 64)
    ledger.record_prediction(path, {**fields, "model_id": "before", "outcome_id": "target_touch"})
    ledger.record_prediction(path, {**fields, "model_id": "after", "outcome_id": "settlement"})
    row = BA.build(path, [dict(name="x", before_model_id="before", after_model_id="after")])["rows"][0]
    assert row["pairs"] == 0


def test_current_report_refuses_a_model_id_reused_for_multiple_weights(tmp_path):
    import research_road90_ledger as ledger

    path = tmp_path / "scoped.jsonl"
    fields = dict(market="M1", side="yes", horizon_s=180, entry_ask=.40, target=.65, probability=.60)
    ledger.record_prediction(path, {**fields, "decision_t": 100., "model_id": "before", "model_digest": "a" * 64})
    ledger.record_prediction(path, {**fields, "decision_t": 101., "model_id": "before", "model_digest": "b" * 64})
    with pytest.raises(ValueError, match="multiple model digests"):
        BA.build(path, [dict(name="x", before_model_id="before", after_model_id="after")])
