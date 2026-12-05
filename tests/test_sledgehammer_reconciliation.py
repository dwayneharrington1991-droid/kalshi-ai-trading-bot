import gzip
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_research_forecast as master
import verify_sledgehammer_development as verify


def test_master_forecast_uses_fresh_asof_quote_and_conditional_time(monkeypatch):
    def q(t, bid, ask):
        return {"t": t, "quote_age": 0, "ub": bid, "ua": ask, "ubs": 1, "uas": 1}

    market, times = master.prepare_market({"opens_at": verify.contract.TRAIN_START, "ticker": "EXAMPLE",
                                           "fee_multiplier": 1, "rows": [q(30, .40, .41), q(40, .70, .71)]})
    monkeypatch.setattr(verify.contract, "feature_map", lambda *args: {"horizon_s": 300, "decision_bid": .40})

    def predict(records):
        assert records[0]["base"][:2] == [.40, .41]
        return [np.array([.2, .4] + [.4] * 8)]

    def bid_forecast(level, horizon):
        def infer(matrix):
            assert matrix[:, verify.contract.INPUTS.index("horizon_s")].tolist() == [horizon]
            return np.full(len(matrix), level)

        return infer

    result = master.forecast_snapshot(market, times, 31, "UP", 5, {"present": True}, {}, {3: predict},
                                      {h: {q: bid_forecast(.4 + q / 10, h) for q in verify.contract.QUANTILES}
                                       for h in verify.hazard.HORIZONS})
    assert result["status"] == "RESEARCH_ONLY"
    assert result["targets"][0]["exit_bid"] == .48
    assert result["targets"][0]["horizons"][120] == {"target_probability": .4, "seconds_given_target_hit": 30.,
                                                    "median_hit_bin_seconds": [0, 30]}
    assert result["future_bid_quantiles"][120][.5] == .45
    assert master.forecast_snapshot(market, times, 37, "UP", 5, {}, {}, {3: predict})["status"] == "UNAVAILABLE"
    json.dumps(result, allow_nan=False)


def test_curve_rejects_crossed_temporal_inference():
    with pytest.raises(ValueError, match="invalid cumulative"):
        verify.hazard.target_curve([.5, .3] + [0.] * 8)


def test_audit_checks_transfer_digest_and_prospective_boundary(tmp_path):
    c = verify.contract
    path = tmp_path / "kalshi.jsonl.gz"
    with gzip.open(path, "wt") as stream:
        stream.write(json.dumps({"opens_at": c.TRAIN_START, "closes_at": "2026-12-01T00:15:00+00:00",
                                 "ticker": "EXAMPLE", "cols": verify.sc.COLS, "rows": [], "fee_multiplier": 1},
                                separators=(",", ":")) + "\n")
    manifest = {"since": c.TRAIN_START, "until_exclusive": c.TEST_END, "market_count": 1, "kalshi_quote_rows": 0,
                "files": {path.name: {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    out = verify.audit(tmp_path)
    assert out["five_second_entry_audit"]["train"]["markets"] == 1
    assert not out["minimum_hazard_market_counts_present"]
    manifest["files"][path.name]["sha256"] = "bad"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="digest mismatch"):
        verify.audit(tmp_path)
    manifest["until_exclusive"] = "2026-12-02T03:45:00+00:00"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="eligible whole markets"):
        verify.audit(tmp_path)
