"""Read-only inference runner: causality (truncation invariance), flags, no alert/order, validation, reproducibility.
Runs on a real recording when present; skipped otherwise."""
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

import pytest
import research_road90_book as BK
import research_road90_inference_runner as R
import research_road90_engine_interface as I

REC = Path(os.path.expanduser("~")) / ".kalshi-research" / "recordings" / "ws_1797043383.jsonl.gz"
pytestmark = pytest.mark.skipif(not REC.exists(), reason="recording not present on this machine")


def _pick_decision():
    """A ticker and a decision time where the book is valid and has a full 100 s of fresh states."""
    counts = Counter()
    last_rt = {}
    for rec in BK.iter_records(REC):
        if rec.get("type") == "orderbook_snapshot":
            counts[rec["msg"]["market_ticker"]] += 1
            last_rt[rec["msg"]["market_ticker"]] = float(rec.get("received_at", 0))
    ticker = counts.most_common(1)[0][0]
    t_end = last_rt[ticker]
    t = t_end - 5
    for _ in range(40):
        states, _ = R.snapshot([REC], ticker, t)
        if states and states[-1][0] >= t - 2 and len(states) >= 100:
            return ticker, t
        t -= 60
    pytest.skip("no decision time with a full window on this recording")


def test_record_flags_and_outputs_are_research_only():
    ticker, t = _pick_decision()
    rec = R.run([REC], ticker, t)
    assert rec["research_only"] is True and rec["alert"] is False and rec["order"] is False
    assert rec["emitted_at"] == rec["decision_t"] == t
    assert len(rec["outputs"]) == 7
    for o in rec["outputs"]:
        out = I.EngineOutput(**{k: v for k, v in o.items()})
        out.validate()
        assert all(v <= t for v in out.input_receipts.values())


def test_output_is_invariant_to_messages_after_decision_time(tmp_path):
    ticker, t = _pick_decision()
    full = R.run([REC], ticker, t)
    trunc = tmp_path / "trunc.jsonl"
    with open(trunc, "w", encoding="utf-8") as fh:
        for rec in BK.iter_records(REC):
            if float(rec.get("received_at", 0.0)) <= t:
                fh.write(json.dumps(rec) + "\n")
    cut = R.run([trunc], ticker, t)
    assert full["outputs"] == cut["outputs"]


def test_reproducible_across_runs():
    ticker, t = _pick_decision()
    a = R.run([REC], ticker, t)
    b = R.run([REC], ticker, t)
    assert a == b


def test_reader_accepts_plain_text_and_gzip(tmp_path):
    rows = [{"type": "connected", "received_at": 1.0}, {"type": "connected", "received_at": 2.0}]
    plain = tmp_path / "p.jsonl"
    plain.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    import gzip
    gz = tmp_path / "g.jsonl.gz"
    gz.write_bytes(gzip.compress(("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")))
    assert list(BK.iter_records(plain)) == rows
    assert list(BK.iter_records(gz)) == rows
