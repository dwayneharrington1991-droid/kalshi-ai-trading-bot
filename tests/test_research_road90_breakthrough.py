import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_breakthrough as trial  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def rows(start, stop, group):
    return [{"ticker": f"{group}{i}", "open": i * 900, "known": i * 900 + 500, "ask": .42, "bid": .40,
             "spread": .02, "momentum": .01 * (i % 4), "age": .1, "side": "UP", "status": "observed",
             "book": (i % 3, .2), "proxy_reference": (i % 4, .1), "engines": {}, "risk_bound": .45,
             "labels": {"gross_hit_30c": i % 2, "gross_net_30c": .04 if i % 2 else -.02}}
            for i in range(start, stop)]


def test_forward_threshold_never_sees_later_markets_or_assessment_outcomes(monkeypatch):
    monkeypatch.setattr(trial, "MIN_TRADE_MARKETS", 2)
    fit, assessment = rows(0, 24, "fit"), rows(25, 35, "assessment")

    def predict(a, b):
        assert max(r["open"] + 900 for r in a) < min(r["open"] for r in b)
        assert {r["ticker"] for r in a}.isdisjoint(r["ticker"] for r in b)
        return np.asarray([.8 if (r["open"] // 900) % 2 else .3 for r in b])

    p = predict(fit, assessment)
    result = trial.policy(fit, assessment, predict, p, 30)
    assert result["past_only_threshold"] == .8 and result["assessment"]["selected"] == 5
    for row in assessment:
        row["labels"]["gross_net_30c"] = -.30
    degraded = trial.policy(fit, assessment, predict, p, 30)
    assert degraded["past_only_threshold"] == result["past_only_threshold"]
    assert degraded["assessment"]["average_loss"] == pytest.approx(-.3)


def test_matched_families_surface_missing_flow_and_score_auc(monkeypatch):
    fit, assess = rows(0, 50, "fit"), rows(51, 63, "assessment")
    for row in assess[:10]:
        row["book"] = None
    monkeypatch.setattr(trial, "MIN_MARKETS", 5)
    monkeypatch.setattr(trial, "MIN_TRADE_MARKETS", 2)

    def hgb(a, b, target, keys):
        return np.linspace(.2, .7, len(b)) if len(a) >= 5 and b else None

    def simple(a, b, target, names):
        return {"quote_logistic": np.full(len(b), .5)}

    monkeypatch.setattr(trial, "hgb_predict", hgb)
    monkeypatch.setattr(trial, "train_forecasts", simple)
    result = trial.compare(fit, assess, 30, ())["families"]
    assert result["executed_flow"]["status"] == "INSUFFICIENT_COVERAGE"
    assert result["book"]["metrics"]["quote_hgb"]["rows"] == result["book"]["metrics"]["book"]["rows"] == 2
    assert result["book"]["metrics"]["quote_hgb"]["auc"] is not None


def test_flow_rejects_unattested_bucket_timestamps(tmp_path):
    path, receipt = tmp_path / "flow.gz", tmp_path / "receipt.json"
    path.write_bytes(b"private")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    plan = Registry("pin", {"fit": (0, 900)}, 0)
    receipt.write_text(json.dumps({"schema": "road90-received-flow.v1", "registry_sha256": "pin", "phase": "fit",
                                   "flow_sha256": digest, "timestamp_semantics": "bucket_open"}))
    with pytest.raises(ValueError, match="closed-bucket"):
        trial.flow_projection(path, digest, receipt, hashlib.sha256(receipt.read_bytes()).hexdigest(), plan, "fit")


def test_cli_requires_offbox_before_opening_phase_packets(monkeypatch, capsys):
    plan = Registry("pin", {"fit": (0, 900), "calibration": (1800, 2700), "prospective": (3600, 4500)}, 0)
    monkeypatch.setattr(trial, "registry", lambda *args: plan)
    monkeypatch.setattr(trial, "guard_cohort", lambda *args: None)
    monkeypatch.setattr(trial, "pinned_json", lambda *args: {"road90_breakthrough": {
        "protocol_sha256": "protocol", "engine_versions": {}, "include_flow": False}})
    monkeypatch.setattr(trial, "protocol_sha256", lambda: "protocol")
    monkeypatch.setattr(trial, "utc_now", lambda: 3000)
    monkeypatch.delenv("SLEDGEHAMMER_OFFBOX_WORKER", raising=False)
    monkeypatch.setattr(trial, "phase_quotes", lambda *args: pytest.fail("opened quote archive before off-box preflight"))
    monkeypatch.setattr(sys, "argv", ["road90", "--registry", "registry", "--registry-sha256", "pin",
                                     "--fit-quotes", "fit", "--fit-quotes-sha256", "pin",
                                     "--calibration-quotes", "cal", "--calibration-quotes-sha256", "pin"])
    with pytest.raises(SystemExit):
        trial.main()
    assert "off-box worker" in capsys.readouterr().err
