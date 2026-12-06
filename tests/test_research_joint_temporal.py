from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_joint_temporal as temporal  # noqa: E402


def test_actual_quote_opportunities_include_both_sides_and_keep_unknown_labels():
    # A valid price touch without displayed size cannot become a future bid.
    book = []
    for t in range(0, 900, 5):
        book.append({"t": t, "quote_age": 0., "ub": .34, "ua": .36, "ubs": int(t < 100), "uas": 1,
                     "db": .47, "da": .50, "dbs": 1, "das": 1})
    tape = [{"ticker": "TEST", "rows": book}]
    examples = temporal.opportunities(tape, 5)
    assert any(quote[0] == pytest.approx(.34) for quote in examples["quotes"])
    assert any(quote[0] == pytest.approx(.47) for quote in examples["quotes"])
    assert np.isnan(examples["y"][0]).all()
    assert np.isfinite(examples["y"][1]).all()
    assert examples["counts"]["no_decision_quote"] > 0


@pytest.mark.parametrize("name", temporal.MODELS)
def test_encoder_never_changes_an_earlier_state_when_future_frames_change(name):
    torch = pytest.importorskip("torch")
    model = temporal.build(name).eval()
    x = torch.rand(3, temporal.STEPS, temporal.CHANNELS)
    future_mutation = x.clone()
    future_mutation[:, 4:] += 100
    torch.testing.assert_close(model.encode(x)[:, :4], model.encode(future_mutation)[:, :4])
    q = model(x)
    assert q.shape == (3, 4, 3) and (q.diff(dim=2) >= 0).all()


def test_nan_mask_has_no_gradient_and_serialization_preserves_inference(tmp_path):
    torch = pytest.importorskip("torch")
    x = torch.zeros(1, 4, 3, requires_grad=True)
    y = torch.tensor([[.2, float("nan"), .8, float("nan")]])
    temporal.quantile_loss(x, y).backward()
    assert torch.isfinite(x.grad).all()
    assert torch.count_nonzero(x.grad[:, [1, 3]]) == 0

    model = temporal.build("gru").eval()
    path = tmp_path / "weights.npz"
    temporal.save(path, model, {"architecture": "gru", "registry": "test"})
    restored, _ = temporal.load(path, temporal.digest(path), {"registry": "test"})
    input_data = {"x": np.full((4, temporal.STEPS, temporal.CHANNELS), .25, dtype=np.float32)}
    np.testing.assert_array_equal(temporal.predict(restored, input_data), temporal.predict(model, input_data))
    with pytest.raises(ValueError, match="provenance"):
        temporal.load(path, temporal.digest(path), {"registry": "wrong"})


def test_synthetic_fit_calibrate_and_heldout_comparison():
    pytest.importorskip("torch")

    def data(prefix, drift):
        x = np.full((32, temporal.STEPS, temporal.CHANNELS), .34, dtype=np.float32)
        quotes = np.column_stack((x[:, -1, 0], np.full(32, .36)))
        y = np.full((32, len(temporal.HORIZONS)), .35 + drift, dtype=np.float32)
        y[1, 0] = np.nan
        return {"x": x, "quotes": quotes, "y": y, "markets": [f"{prefix}{i}" for i in range(32)], "counts": {}}

    fit, cal, independent = data("fit", 0), data("cal", .01), data("test", .02)
    model = temporal.train(fit, "tcn")
    baseline = temporal.empirical_fit(fit)
    padding = temporal.calibrate(cal, temporal.predict(model, cal))
    baseline_padding = temporal.calibrate(cal, temporal.empirical_predict(baseline, cal))
    result = temporal.score(independent, temporal.predict(model, independent),
                            temporal.empirical_predict(baseline, independent), padding, baseline_padding)
    assert result["observed_markets"] == 32 and result["markets_with_any_missing_or_expired_outcome"] == 1
    assert result["horizons"][60]["observed"] == 31
    assert result["horizons"][300]["empirical_mae"] == pytest.approx(.02, abs=1e-6)


def test_cli_refuses_early_prospective_even_when_files_are_present(tmp_path, monkeypatch, capsys):
    import json

    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"schema": "sledgehammer-cohort.v1", "registered_at": "2030-11-30T00:00Z",
                               "windows": {"fit": ["2030-12-01T00:00Z", "2030-12-01T01:00Z"],
                                           "calibration": ["2030-12-02T00:00Z", "2030-12-02T01:00Z"],
                                           "prospective": ["2030-12-03T00:00Z", "2030-12-03T01:00Z"]},
                               "protected_windows": {"other": ["2030-12-04T00:00Z", "2030-12-04T01:00Z"]},
                               "joint_temporal_bid": {"protocol_sha256": temporal.protocol_sha256(),
                                                      "architecture": "gru", "delay": 5}}))
    plan = temporal.registry(reg, temporal.digest(reg))
    monkeypatch.setattr(temporal, "preflight", lambda: None)
    monkeypatch.setattr(temporal, "utc_now", lambda: plan.spans["prospective"][1] - 1)
    monkeypatch.setattr(temporal, "load", lambda *a: pytest.fail("artifact opened early"))
    monkeypatch.setattr(sys, "argv", ["temporal", "evaluate", "--registry", str(reg),
                                     "--registry-sha256", temporal.digest(reg), "--architecture", "gru", "--delay", "5",
                                     "--artifact", str(tmp_path / "sealed-artifact"), "--artifact-sha256", "absent",
                                     "--prospective", str(tmp_path / "sealed"), "--prospective-sha256", "absent"])
    with pytest.raises(SystemExit):
        temporal.main()
    assert "prospective data are still sealed" in capsys.readouterr().err


def test_full_cli_synthetic_freeze_and_prospective_scoring(tmp_path, monkeypatch, capsys):
    import gzip
    import json
    from datetime import datetime, timezone
    from research_scalp import COLS

    pytest.importorskip("torch")

    def iso(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()

    first = datetime(2030, 12, 1, tzinfo=timezone.utc).timestamp()
    windows = {key: [iso(first + i * 86400), iso(first + i * 86400 + 31 * 900)]
               for i, key in enumerate(("fit", "calibration", "prospective"))}
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"schema": "sledgehammer-cohort.v1", "registered_at": iso(first - 86400),
                               "windows": windows, "protected_windows": {"sealed": [iso(first + 4 * 86400),
                                                                                iso(first + 5 * 86400)]},
                               "joint_temporal_bid": {"protocol_sha256": temporal.protocol_sha256(),
                                                      "architecture": "tcn", "delay": 5}}))

    def bundle(phase, day):
        path = tmp_path / phase
        path.mkdir()
        archive = path / "kalshi.jsonl.gz"
        points = []
        for t in range(0, 900, 5):
            bid = .36 + (t % 20) / 1000
            row = {"t": t, "quote_age": 0., "ub": bid, "ua": .39, "ubs": 3, "uas": 4,
                   "db": .60, "da": .63, "dbs": 4, "das": 3}
            points.append([row.get(col) for col in COLS])
        with gzip.open(archive, "wt") as file:
            for k in range(31):
                opened = first + day * 86400 + k * 900
                print(json.dumps({"ticker": f"KXBTC15M-SYNTHETIC-{day}-{k}", "opens_at": iso(opened),
                                  "closes_at": iso(opened + 900), "fee_multiplier": 1, "rows": points, "cols": COLS},
                                 separators=(",", ":")), file=file)
        manifest = path / "manifest.json"
        lo, hi = windows[phase]
        manifest.write_text(json.dumps({"since": lo, "until_exclusive": hi, "market_count": 31,
                                         "kalshi_quote_rows": len(points) * 31,
                                         "files": {archive.name: {"bytes": archive.stat().st_size,
                                                                 "sha256": temporal.digest(archive)}}}))
        return [f"--{phase}", str(path), f"--{phase}-sha256", temporal.digest(manifest)]

    artifact = tmp_path / "study.npz"
    controls = ["--registry", str(reg), "--registry-sha256", temporal.digest(reg), "--architecture", "tcn",
                "--delay", "5", "--artifact", str(artifact)]
    monkeypatch.setattr(temporal, "preflight", lambda: None)
    monkeypatch.setattr(temporal, "utc_now", lambda: first + 2 * 86400 - 3600)
    monkeypatch.setattr(sys, "argv", ["joint", "freeze", *controls, *bundle("fit", 0), *bundle("calibration", 1)])
    temporal.main()
    freeze = json.loads(capsys.readouterr().out)
    assert freeze["status"] == "SHADOW_FROZEN" and freeze["sha256"] == temporal.digest(artifact)
    monkeypatch.setattr(temporal, "utc_now", lambda: first + 3 * 86400)
    monkeypatch.setattr(sys, "argv", ["joint", "evaluate", *controls, "--artifact-sha256", freeze["sha256"],
                                     *bundle("prospective", 2)])
    temporal.main()
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "PROSPECTIVE_EVALUATED"
    assert report["observed_markets"] == 31
    assert report["horizons"]["60"]["observed"] > report["horizons"]["300"]["observed"]
