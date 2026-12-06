import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import research_master_v1 as master  # noqa: E402
from export_sledgehammer_registered_quotes import phase_range  # noqa: E402
from research_sledgehammer_cohort import Registry, registry  # noqa: E402


def example(head, target_at):
    return {"schema": "master-v1-export.v1", "phase": "fit", "registry_sha256": "test", "head": head, "rows": [{
        "ticker": "KXBTC15M-SYNTH", "opens_at": 900, "side": "UP", "decision_at": 900,
        "quote_at": 899, "quote_event_at": 898, "bid": .3, "ask": .31, "engines": {"A": {"version": "a1", "received_at": 899, "value": .52}},
        "label": {"kind": "timestamped_btc_reference_pair", "target_at": target_at, "known_at": target_at, "value": 1,
                  "opening_price": 60000, "minute6_price": 60001, "opening_observed_at": 900,
                  "minute6_observed_at": target_at},
    }]}


def test_opening_only_uses_strictly_preopening_receipts():
    plan = Registry("test", {"fit": (900, 2700)}, 0)
    payload = example("first6_btc", 1260)
    versions = {"A": "a1"}
    assert master.parse_rows(payload, plan, "fit", "first6_btc", versions)[0]
    payload["rows"][0]["engines"]["A"]["received_at"] = 900
    rows, counts = master.parse_rows(payload, plan, "fit", "first6_btc", versions)
    assert not rows and counts["engine_A_unavailable"] == 1
    payload["rows"][0]["quote_event_at"] = 890
    assert master.parse_rows(payload, plan, "fit", "first6_btc", versions)[1]["quote_unavailable"] == 1
    payload["rows"][0]["quote_event_at"] = 898
    payload["rows"][0]["quote_at"] = 900
    assert master.parse_rows(payload, plan, "fit", "first6_btc", versions)[1]["quote_unavailable"] == 1


def test_different_label_target_or_late_publication_cannot_enter_fit():
    plan = Registry("test", {"fit": (900, 2700)}, 0)
    payload = example("first6_btc", 1800)
    with pytest.raises(ValueError, match="cross-phase label"):
        master.parse_rows(payload, plan, "fit", "first6_btc", {"A": "a1"})
    payload["rows"][0]["label"].update(target_at=1260, known_at=2701)
    with pytest.raises(ValueError, match="cross-phase label"):
        master.parse_rows(payload, plan, "fit", "first6_btc", {"A": "a1"})
    payload["rows"][0]["label"].update(known_at=1260, minute6_observed_at=1261)
    with pytest.raises(ValueError, match="reference pair"):
        master.parse_rows(payload, plan, "fit", "first6_btc", {"A": "a1"})
    with pytest.raises(ValueError, match="cannot access prospective"):
        master.parse_rows({}, plan, "prospective", "first6_btc", {"A": "a1"})


def test_benchmark_uses_common_markets_and_separate_target_metrics():
    def rows(prefix):
        return [(f"{prefix}{i}", .3 + .1 * (i % 2), .31 + .1 * (i % 2), [.6 if i % 2 else .3], i % 2)
                for i in range(30)]
    fit = rows("fit")
    cal = rows("cal")
    report = master.benchmark(fit, cal, "opening_settlement", {"A": "a1"})
    assert set(report) == {"fit_mean", "decision_bid", "decision_midpoint", "price_only",
                           "stack", "price_interaction", "without_A"}
    assert report["fit_mean"]["brier"] == .25
    with pytest.raises(ValueError, match="disjoint"):
        master.benchmark(fit, fit, "opening_settlement", {"A": "a1"})


def test_cohort_amendment_preserves_original_and_makes_freeze_possible():
    folder = ROOT / "research_artifacts" / "cohorts"
    old, new = (folder / name for name in ("sledgehammer-cohort-20261208.json",
                                           "sledgehammer-cohort-20261208-amendment.json"))
    original, amendment = (registry(p, hashlib.sha256(p.read_bytes()).hexdigest()) for p in (old, new))
    cal_end = original.spans["calibration"][1]
    with pytest.raises(ValueError, match="must precede"):
        phase_range(original, "calibration", cal_end)
    assert phase_range(amendment, "calibration", cal_end) == original.spans["calibration"]
    assert amendment.spans["prospective"][0] - cal_end == 4 * 3600
    assert json.loads(new.read_bytes())["supersedes_if_adopted_sha256"] == original.digest
    assert new.with_suffix(".json.sha256").read_text().split()[0] == amendment.digest
    with pytest.raises(ValueError, match="still sealed"):
        phase_range(amendment, "prospective", amendment.spans["prospective"][1] - 1)



def test_reused_opening_under_a_second_ticker_is_not_a_second_market():
    payload = example("first6_btc", 1260)
    payload["rows"].append(dict(payload["rows"][0], ticker="KXBTC15M-OTHER"))
    plan = Registry("test", {"fit": (900, 2700)}, 0)
    with pytest.raises(ValueError, match="conflicting market identity"):
        master.parse_rows(payload, plan, "fit", "first6_btc", {"A": "a1"})


def test_frozen_models_survive_json_exactly_and_keep_paired_samples():
    import research_master_v1_frozen as frozen

    def rows(prefix):
        return [(f"{prefix}{i}", .32 + i / 100, .33 + i / 100, [i / 12], int(i % 3 != 0)) for i in range(30)]

    training, cal = rows("fit"), rows("cal")
    artifact = frozen.train(training, cal, "opening_settlement", {"A": "a1"})
    restored = json.loads(json.dumps(artifact, allow_nan=False))
    assert frozen.predict(restored, .38, .39, [.5]) == frozen.predict(artifact, .38, .39, [.5])
    report = frozen.score(restored, rows("test"))
    assert report["observed_rows"] == report["markets"] == 30
    assert report["metric"] == "brier"
    assert tuple(report["models"]["price_only"]["delta95_vs_price_only"]) == (0., 0.)
    with pytest.raises(ValueError, match="input"):
        frozen.predict(restored, .38, .39, [float("nan")])


def test_frozen_cli_refuses_to_open_prospective_inputs_early(tmp_path, monkeypatch, capsys):
    import research_master_v1_frozen as frozen

    reg = tmp_path / "plan.json"
    reg.write_text(json.dumps({"master_v1": {"frozen_protocol_sha256": "bound",
                                             "versions_by_head": {"first6_btc": {"A": "pinned"}}}}))
    monkeypatch.setattr(frozen, "registry", lambda path, digest: Registry(
        digest, {"calibration": (0, 2), "prospective": (3, 9)}, 0))
    monkeypatch.setattr(frozen, "protocol_sha256", lambda: "bound")
    monkeypatch.setattr(frozen, "utc_now", lambda: 8)
    monkeypatch.setattr(sys, "argv", ["master", "evaluate", "--head", "first6_btc", "--registry", str(reg),
                                     "--registry-sha256", hashlib.sha256(reg.read_bytes()).hexdigest(),
                                     "--artifact", str(tmp_path / "missing-artifact"), "--artifact-sha256", "none",
                                     "--prospective", str(tmp_path / "missing-labels"), "--prospective-sha256", "none"])
    with pytest.raises(SystemExit):
        frozen.main()
    assert "prospective phase is still sealed" in capsys.readouterr().err
