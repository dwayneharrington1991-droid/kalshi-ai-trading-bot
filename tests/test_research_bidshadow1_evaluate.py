import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_bidshadow1_evaluate as study  # noqa: E402


def prediction(i, *, d=30):
    return {"kind": "prediction", "ts": study.REGISTERED_AT + 900 + i, "ticker": f"KXBTC15M-{i}", "side": "UP",
            "d": d, "bid": .37, "ask": .40, "q10": .34, "q50": .52, "q90": .60,
            "delay_s": 5, "horizon_s": 120, "artifact_sha256": study.frozen.ARTIFACT_SHA}


def outcome(i, *, d=30):
    return {"kind": "outcome", "ticker": f"KXBTC15M-{i}", "side": "UP", "d": d, "status": "observed",
            "entry": .40, "entry_t": d + 5, "future_bid": .52}


def test_first_step_and_exact_key_remain_paired_and_restart_loss_is_explicit():
    rows = [prediction(1), prediction(1, d=35), outcome(1, d=35), outcome(1),
            prediction(2), prediction(2), outcome(2), prediction(3)]
    report = study.score(rows, study.REGISTERED_AT, study.END)
    assert report["predictions"] == 3
    assert report["outcomes"] == {"observed": 1, "lost_restart": 2}
    assert report["audit"]["duplicate_slot_predictions"] == 2
    assert report["forecast_mae"] == 0.0
    assert not report["meets_registered_rule"]  # an isolated observation has no market-cluster interval


def test_market_clustered_comparison_and_manifest_gates(tmp_path):
    rows = [row for i in range(6) for row in (prediction(i), outcome(i))]
    path = tmp_path / "ledger.jsonl"
    raw = "".join(json.dumps(row) + "\n" for row in rows).encode()
    path.write_bytes(raw)
    receipt = {"schema": "bidshadow1-private-snapshot.v1", "installed_commit": study.INSTALL_COMMIT,
               "installed_at": study.REGISTERED_AT, "captured_at": study.END + 1,
               "artifact_sha256": study.frozen.ARTIFACT_SHA, "bytes": len(raw),
               "sha256": hashlib.sha256(raw).hexdigest()}
    with pytest.raises(ValueError, match="sealed"):
        study.evaluate(tmp_path / "missing", receipt, now=lambda: study.END - 1)
    report = study.evaluate(path, receipt, now=lambda: study.END + 2)
    assert report["observed_markets"] == 6
    assert report["observed_interval_coverage"] == 1
    assert report["paired_mae_delta95"] == [-.15, -.15]
    assert report["meets_registered_rule"]
    with pytest.raises(ValueError, match="digest"):
        study.evaluate(path, {**receipt, "sha256": "0" * 64}, now=lambda: study.END + 2)
