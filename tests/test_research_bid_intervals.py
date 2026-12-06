import gzip
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_bid_intervals as bi
import research_engine_c_examples as ec
import research_exit_confirmation as ex
from research_sledgehammer_cohort import market_stream, registry


def test_registered_windows_refuse_known_and_declared_protection(tmp_path):
    path = tmp_path / "registry.json"
    obj = {"schema": "sledgehammer-cohort.v1", "registered_at": "2026-12-05T00:00Z",
           "windows": {"fit": ["2026-12-08T00:00Z", "2026-12-08T01:00Z"],
                       "calibration": ["2026-12-09T00:00Z", "2026-12-09T01:00Z"],
                       "prospective": ["2026-12-10T00:00Z", "2026-12-10T01:00Z"]},
           "protected_windows": {"other": ["2026-12-11T00:00Z", "2026-12-11T01:00Z"]}}

    def save():
        path.write_text(json.dumps(obj))
        return hashlib.sha256(path.read_bytes()).hexdigest()

    assert registry(path, save()).spans["fit"][0] < registry(path, save()).spans["prospective"][0]
    obj["protected_windows"]["other"] = obj["windows"]["prospective"]
    with pytest.raises(ValueError, match="overlaps"):
        registry(path, save())
    obj["windows"]["fit"] = ["2026-12-06T00:00Z", "2026-12-06T01:00Z"]
    del obj["protected_windows"]["other"]
    obj["protected_windows"]["later"] = ["2026-12-11T00:00Z", "2026-12-11T01:00Z"]
    with pytest.raises(ValueError, match="overlaps"):
        registry(path, save())


def test_bundle_range_must_match_phase_before_opening_quote_archive(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"since":"2026-12-08T00:00Z","until_exclusive":"2026-12-08T01:00Z"}')
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="one registered phase"):
        list(market_stream(tmp_path, digest, (0, 900)))


def test_market_stream_rejects_unordered_markets_even_with_valid_archive_digest(tmp_path):
    start, split, end = (f"2026-12-08T00:{minutes}:00Z" for minutes in ("00", "15", "30"))
    tape = tmp_path / "kalshi.jsonl.gz"
    with gzip.open(tape, "wt") as stream:
        for i, (left, right) in enumerate(((split, end), (start, split))):
            print(json.dumps({"opens_at": left, "closes_at": right, "ticker": f"test{i}", "fee_multiplier": 1,
                              "rows": [], "cols": []}, separators=(",", ":")), file=stream)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"since": start, "until_exclusive": end, "market_count": 2, "kalshi_quote_rows": 0,
                                    "files": {tape.name: {"bytes": tape.stat().st_size,
                                                         "sha256": hashlib.sha256(tape.read_bytes()).hexdigest()}}}))
    with pytest.raises(ValueError, match="unordered"):
        list(market_stream(tmp_path, hashlib.sha256(manifest.read_bytes()).hexdigest(),
                           (bi.contract.epoch(start), bi.contract.epoch(end))))


def test_prospective_scoring_waits_until_close_before_reading_artifact_or_tape(tmp_path, monkeypatch, capsys):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"schema": "sledgehammer-cohort.v1", "registered_at": "2026-12-08T00:00Z",
                                "bid_protocol_sha256": bi.protocol_sha256(), "windows": {
                                    "fit": ["2026-12-08T00:00Z", "2026-12-08T01:00Z"],
                                    "calibration": ["2026-12-09T00:00Z", "2026-12-09T01:00Z"],
                                    "prospective": ["2026-12-10T00:00Z", "2026-12-10T01:00Z"]},
                                "protected_windows": {"other": ["2026-12-11T00:00Z", "2026-12-11T01:00Z"]}}))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(bi, "utc_now", lambda: bi.contract.epoch("2026-12-10T00:59Z"))
    monkeypatch.setattr(sys, "argv", ["bid", "evaluate", "--registry", str(path), "--registry-sha256", digest,
                                      "--artifact", "absent.json", "--artifact-sha256", "absent",
                                      "--prospective", "absent", "--prospective-sha256", "absent"])
    with pytest.raises(SystemExit):
        bi.main()
    assert "prospective phase is still sealed" in capsys.readouterr().err


def make_row(ticker, future):
    return {"ticker": ticker, "bid": .40, "ask": .41, "future": future, "adverse": future < .32,
            "status": "observed", "fee_multiplier": 1.}


def test_interval_uses_one_worst_calibration_score_per_market():
    training = [make_row(f"train{i}", .41) for i in range(20)]
    cal = [make_row(f"cal{i}", .41) for i in range(10)]
    cal.extend([make_row("cal0", .08)] * 100)
    model = bi.fit(training, cal)
    assert model["calibration_markets"] == 10
    assert model["interval_pad"] == pytest.approx(0)
    holdout = [make_row("test", .99)]
    report = bi.score(model, holdout)
    assert report["calibrated_interval"]["simultaneous_market_coverage"] == 0
    assert model["interval_pad"] == pytest.approx(0)


def test_shadow_forecast_withholds_stale_high_price_and_near_close():
    artifact = {"mode": "shadow_only", "schema": "bid-interval-shadow.v1", "delay": 5, "frozen_at_epoch": 80,
                "models": {120: {"pooled": [[-.1, .01, .15], .23], "bands": {}, "interval_pad": .01,
                                  "adverse_fee_multipliers": [1.]}}}
    quote = dict(bid=.40, ask=.41, bid_size=1, ask_size=1, received_at=1088, decision=1090, closes=1900, fee_multiplier=1)
    result = bi.shadow_quote(artifact, **quote)["horizons"][120]
    assert result["estimated_median_bid"] == pytest.approx(.41)
    assert result["unvalidated_adverse_net_estimate"] == .23
    changed_fee = bi.shadow_quote(artifact, **{**quote, "fee_multiplier": 2})["horizons"][120]
    assert "unvalidated_adverse_net_estimate" not in changed_fee
    for override in ({"received_at": 1080}, {"closes": 1200}, {"ask": .71}, {"bid_size": 0}, {"decision": 1091}):
        assert bi.shadow_quote(artifact, **{**quote, **override})["horizons"] == {}


def test_digest_verified_artifact_refuses_invalid_quantiles(tmp_path):
    doc = {"mode": "shadow_only", "schema": "bid-interval-shadow.v1", "delay": 5, "frozen_at_epoch": 100,
           "registry_sha256": "registered", "protocol_sha256": bi.protocol_sha256(),
           "models": {str(h): None for h in bi.HORIZONS}}
    doc["models"]["120"] = {"pooled": [[.1, -.2, .2], .23], "bands": {}, "interval_pad": 0,
                            "adverse_fee_multipliers": [1]}
    path = tmp_path / "artifact.json"
    path.write_text(json.dumps(doc))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="invalid shadow forecast parameters"):
        bi.load_shadow(path, digest, "registered")


def test_deterioration_requires_midpoint_decline_without_future_quotes():
    def q(t, bid, ask):
        return {"t": t, "quote_age": 0, "ub": bid, "ua": ask, "ubs": 1, "uas": 1}

    rows = [q(10, .40, .42), q(20, .39, .43), q(30, .38, .44), q(40, .20, .23)]
    times = [r["t"] for r in rows]
    assert not ex.confirms(rows, times, "UP", 2)
    rows[1]["ua"], rows[2]["ua"] = .41, .40
    assert ex.confirms(rows, times, "UP", 2)


def test_engine_c_side_orientation_keeps_quote_side_and_return_sign_aligned():
    up = np.array([[[2., 10., 3., 20., 4.]]])
    down = ec.orient(up, "DOWN")
    assert down.tolist() == [[[3., 20., 2., 10., -4.]]]
    assert up.tolist() == [[[2., 10., 3., 20., 4.]]]
