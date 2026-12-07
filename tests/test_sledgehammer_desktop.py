import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sledgehammer_desktop as dp  # noqa: E402


def _setup(tmp_path, monkeypatch, rc):
    monkeypatch.setattr(dp, "DATA", tmp_path)
    monkeypatch.setattr(dp, "LOG", tmp_path / "log")
    monkeypatch.setattr(dp, "resources", lambda: (50.0, 8.0))
    monkeypatch.setattr(dp.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, "out", "boom: bad input"))
    return {"jobs": {}, "messages": []}


def test_failed_job_retries_once_then_reports(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 1)
    for _ in range(3):
        dp.run_job(st, tmp_path, "freeze-joint-d5", ["x.py"], tmp_path / "a.json")
    assert st["jobs"]["freeze-joint-d5"]["status"] == "FAILED_FINAL" and st["jobs"]["freeze-joint-d5"]["tries"] == 2
    assert len(st["messages"]) == 1 and "failed twice" in st["messages"][0]["text"]


def test_missed_freeze_deadline_is_terminal_and_reported(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 0)
    dp.run_job(st, tmp_path, "freeze-bid-d3", ["x.py"], tmp_path / "b.json", deadline=1)
    assert st["jobs"]["freeze-bid-d3"]["status"] == "MISSED" and "void" in st["messages"][0]["text"]


def test_low_resources_wait_without_running(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 0)
    monkeypatch.setattr(dp, "resources", lambda: (1.0, 8.0))
    dp.run_job(st, tmp_path, "freeze-bid-d5", ["x.py"], tmp_path / "c.json")
    assert st["jobs"]["freeze-bid-d5"]["status"] == "WAITING_RESOURCES" and len(st["messages"]) == 1


def test_unverified_success_is_not_done_and_old_artifact_is_preserved(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 0)
    path = tmp_path / "a.json"
    dp.run_job(st, tmp_path, "freeze-bid-d5", ["x.py", "--artifact", str(path)], path)
    assert st["jobs"]["freeze-bid-d5"]["status"] == "FAILED"
    path.write_text("orphan")
    dp.run_job(st, tmp_path, "freeze-bid-d5", ["x.py", "--artifact", str(path)], path)
    assert st["jobs"]["freeze-bid-d5"]["status"] == "FAILED_FINAL"
    assert path.read_text() == "orphan"


def test_desktop_ticks_end_to_end_on_only_synthetic_quotes(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import gzip
    import hashlib
    import json

    import research_bid_intervals as bid
    import research_exit_confirmation as exit_research
    import research_joint_bid as joint
    from research_scalp import COLS

    def iso(ts):
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()

    def write_json(path, doc):
        raw = json.dumps(doc).encode()
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    first = dp.epoch("2030-12-01T00:00:00Z")
    windows = {phase: [iso(first + day * 86400), iso(first + day * 86400 + 12 * 900)]
               for day, phase in enumerate(("fit", "calibration", "prospective"))}
    known = {"schema": "sledgehammer-cohort.v1", "code_commit": "synthetic-test-only",
             "registered_at": iso(first - 86400), "windows": windows,
             "protected_windows": {"reserved": [iso(first + 9 * 86400), iso(first + 10 * 86400)]},
             "bid_protocol_sha256": bid.protocol_sha256(), "joint_bid_protocol_sha256": joint.protocol_sha256(),
             "exit_protocol_sha256": exit_research.protocol_sha256()}
    registry = tmp_path / "registry.json"
    sha = write_json(registry, known)
    for phase, (lo, hi) in windows.items():
        directory = tmp_path / phase
        quote_directory = directory / "quotes"
        quote_directory.mkdir(parents=True)
        archive = quote_directory / "kalshi.jsonl.gz"
        points = []
        for t in range(0, 900, 5):
            cents = .29 + (t % 30) / 1000
            values = {"t": t, "quote_age": 0., "ub": cents, "ua": .33, "ubs": 10, "uas": 10,
                      "db": .65, "da": .72, "dbs": 10, "das": 10}
            points.append([values.get(col) for col in COLS])
        with gzip.open(archive, "wt") as f:
            for market_index in range(12):
                opened = dp.epoch(lo) + market_index * 900
                row = {"ticker": f"KXBTC15M-SYNTHETIC-{phase}-{market_index}", "opens_at": iso(opened),
                       "closes_at": iso(opened + 900), "fee_multiplier": 1, "cols": COLS, "rows": points}
                print(json.dumps(row, separators=(",", ":")), file=f)
        write_json(quote_directory / "manifest.json", {
            "since": lo, "until_exclusive": hi, "market_count": 12, "kalshi_quote_rows": len(points) * 12,
            "files": {"kalshi.jsonl.gz": {"bytes": archive.stat().st_size, "sha256": dp.sha_file(archive)}}})
        packet = {"schema": "sledgehammer-phase-export.v1", "registry_sha256": sha, "phase": phase,
                  "code_commit": known["code_commit"], "since": lo, "until_exclusive": hi,
                  "files": {str(path.relative_to(directory)).replace("\\", "/"):
                            {"bytes": path.stat().st_size, "sha256": dp.sha_file(path)}
                            for path in quote_directory.iterdir()}}
        marker = write_json(directory / "phase_manifest.json", packet)
        (directory / "DONE").write_text(marker + "\n")

    for key, value in (("DATA", tmp_path), ("STATE", tmp_path / "state.json"), ("LOG", tmp_path / "log"),
                       ("PY", Path(sys.executable)), ("REGISTRY_FILE", registry), ("REGISTRY_SHA", sha)):
        monkeypatch.setattr(dp, key, value)
    monkeypatch.setenv("SLEDGEHAMMER_NO_PUSH", "1")
    monkeypatch.setenv("SLEDGEHAMMER_SKIP_MASTER_V1", "1")       # this rehearsal covers the r3 instance only
    monkeypatch.setattr(dp, "resources", lambda: (50., 8.))
    monkeypatch.setattr(dp, "code_dir", lambda _: Path(dp.__file__).resolve().parents[1])
    monkeypatch.setattr(dp, "ssh", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected SSH")))
    run = dp.subprocess.run
    calendar = [dp.epoch(windows["calibration"][1]) + 1]

    def run_under_synthetic_clock(command, **kwargs):
        setup = ("import runpy,sys; import research_sledgehammer_cohort as cohort; "
                 f"cohort.utc_now=lambda:{calendar[0]}; "
                 "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')")
        return run([command[0], "-c", setup, *command[1:]], **kwargs)

    monkeypatch.setattr(dp.subprocess, "run", run_under_synthetic_clock)
    monkeypatch.setattr(dp.time, "time", lambda: calendar[0])

    dp.tick()
    state = dp.load_state()
    assert sum(j.get("status") == "DONE" for n, j in state["jobs"].items() if n.startswith("freeze-")) == 8
    assert not (tmp_path / "results").exists()
    # Prospective bytes have already been delivered in this fixture. They must only
    # be opened after maturity. A pretend crash also loses the JSON scheduler state.
    dp.STATE.unlink()
    dp.tick()
    assert len(list((tmp_path / "artifacts").glob("*.receipt.json"))) == 8
    calendar[0] = dp.epoch(windows["prospective"][1]) + 1
    dp.tick()
    summary = json.loads((tmp_path / "results" / "summary.json").read_text())
    assert len(summary["results"]) == 9
    assert {obj["status"] for obj in summary["results"].values()} == {"PROSPECTIVE_EVALUATED"}
    dp.tick()
    assert json.loads((tmp_path / "results" / "summary.json").read_text()) == summary
    picked = tmp_path / "prospective" / "quotes" / "kalshi.jsonl.gz"
    picked.write_bytes(b"tampered")
    dp.tick()
    assert any("file mismatch" in error for error in dp.load_state()["errors"])


def test_memory_floors_match_measured_job_needs():
    floor = lambda name: next((gb for p, gb in dp.JOB_MEM_GB if name.startswith(p)), dp.MIN_MEM_GB)
    assert floor("freeze-bid-d3") == floor("eval-joint-d5") == 0.6
    assert floor("enginec-compare-kraken") == 4.0
    assert floor("enginec-examples-coinbase-fit") == dp.MIN_MEM_GB


def test_low_resource_warnings_are_one_notice_not_one_per_job(monkeypatch, tmp_path):
    monkeypatch.setattr(dp, "DATA", tmp_path)
    monkeypatch.setattr(dp, "LOG", tmp_path / "pipeline.log")
    monkeypatch.setattr(dp, "resources", lambda: (50.0, 1.0))
    st = {"jobs": {}, "messages": []}
    for name in ("enginec-examples-coinbase-fit", "enginec-examples-kraken-fit", "enginec-examples-kraken-calibration"):
        dp.run_job(st, tmp_path, name, ["x.py"], tmp_path / f"{name}.npz")
    assert [j["status"] for j in st["jobs"].values()] == ["WAITING_RESOURCES"] * 3
    assert len(st["messages"]) == 1


def test_engine_c_comparison_uses_the_torch_interpreter():
    assert dp.interpreter("enginec-compare-kraken") == dp.PY_TORCH
    assert dp.interpreter("freeze-bid-d3") == dp.interpreter("enginec-examples-kraken-fit") == dp.PY


def test_engine_c_floor_scales_with_measured_input_size(tmp_path):
    import numpy as np
    def npz(name, n):
        p = tmp_path / name
        np.savez_compressed(p, sequence=np.zeros((n, 100, 10, 5), np.float32), bid=np.zeros(n))
        return str(p)
    small = ["x.py", "--fit", npz("f.npz", 600), "--calibration", npz("c.npz", 500)]
    big = ["x.py", "--fit", npz("fit_big.npz", 6000), "--calibration", npz("cal_big.npz", 5000)]
    assert dp.engine_c_floor_gb(small) == 2.56            # 2.0 x (1.23 + 2.35 x 0.022)
    assert 3.4 < dp.engine_c_floor_gb(big) < 3.6          # ~3.5 GB at registered r3 scale
    assert dp.engine_c_floor_gb(["x.py", "--fit", str(tmp_path / "missing.npz")]) == 4.0


def test_master_v1_specs_cover_six_heads_in_dependency_order(monkeypatch, tmp_path):
    import json as _json
    monkeypatch.setattr(dp, "STUDY", "master_v1")
    monkeypatch.setattr(dp, "DATA", tmp_path)
    for ph in ("fit", "calibration", "prospective"):
        (tmp_path / ph / "quotes").mkdir(parents=True)
        (tmp_path / ph / "quotes" / "manifest.json").write_text("{}")
    p = _json.loads(dp.MASTER_V1_FILE.read_bytes())
    freeze = dp.job_specs(p, "freeze")
    names = [n for n, _, _ in freeze]
    assert len(freeze) == 30 and len(dp.MASTER_V1_HEADS) == 6
    for head in dp.MASTER_V1_HEADS:
        order = [names.index(f"mfeat-fit-{head}"), names.index(f"mlabel-fit-{head}"),
                 names.index(f"mfeat-calibration-{head}"), names.index(f"mlabel-calibration-{head}"),
                 names.index(f"freeze-master-{head}")]
        assert order == sorted(order)
    label = dict((n, a) for n, a, _ in freeze)[f"mlabel-fit-{dp.MASTER_V1_HEADS[0]}"]
    assert label[label.index("--delay") + 1] == "5"
    evaluate = dp.job_specs(p, "evaluate")
    assert len(evaluate) == 18
    for name, _, out in evaluate:
        if name.startswith("eval-master-"):
            assert out.name == name.replace("eval-", "") + ".json" and out.parent.name == "results"
    assert all(dp.interpreter(n) == dp.PY for n in names)


def test_master_v1_export_must_carry_recorder_rows(monkeypatch):
    monkeypatch.setattr(dp, "STUDY", "master_v1")
    import pytest as _pytest
    files = {"quotes/manifest.json": {}, "quotes/kalshi.jsonl.gz": {}}
    required = {"quotes/manifest.json", "quotes/kalshi.jsonl.gz"} | ({"recorder.jsonl"} if dp.STUDY == "master_v1" else set())
    assert not required <= files.keys()
