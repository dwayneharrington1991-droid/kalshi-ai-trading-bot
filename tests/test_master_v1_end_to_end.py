"""Hermetic rehearsal of the MASTER v1 desktop instance: synthetic registry, quotes and recorder rows only.

Runs the real desktop scheduler and the real registered tools (as subprocesses under a synthetic clock) through
features -> executable labels -> freeze -> evaluation for all six heads. Nothing here touches the real export
folders, state files, Oracle, or the adopted registration."""
from datetime import datetime, timezone
from pathlib import Path
import gzip
import hashlib
import json
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sledgehammer_desktop as dp  # noqa: E402

MARKETS = 90                                                   # research_master_v1.MIN_MARKETS is 30


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _write_json(path, doc):
    raw = json.dumps(doc).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _build(tmp_path):
    import research_master_executable_labels as labels
    import research_master_feature_packet as packet
    import research_master_v1_frozen as frozen
    from research_master_feature_packet import MAPPER
    from research_master_v1 import LOCAL_QUOTE_CLOCK
    from research_scalp import COLS

    adopted = json.loads(dp.MASTER_V1_FILE.read_bytes())
    versions_by_head = {h: adopted["master_v1"]["versions_by_head"][h] for h in dp.MASTER_V1_HEADS}
    first = dp.epoch("2030-12-01T00:00:00Z")
    windows = {phase: [_iso(first + day * 86400), _iso(first + day * 86400 + MARKETS * 900)]
               for day, phase in enumerate(("fit", "calibration", "prospective"))}
    known = {"schema": "sledgehammer-cohort.v1", "code_commit": "synthetic-test-only",
             "registered_at": _iso(first - 86400), "windows": windows,
             "protected_windows": {"reserved": [_iso(first + 9 * 86400), _iso(first + 10 * 86400)]},
             "master_executable_label_protocol_sha256": labels.protocol_sha256(),
             "master_v1": {"executable_delay_seconds": 5, "quote_clock": LOCAL_QUOTE_CLOCK,
                           "feature_packet_protocol_sha256": packet.protocol_sha256(),
                           "frozen_protocol_sha256": frozen.protocol_sha256(),
                           "versions_by_head": versions_by_head}}
    registry = tmp_path / "registry.json"
    sha = _write_json(registry, known)
    channel_versions = {}
    for versions in versions_by_head.values():
        for engine, version in versions.items():
            channel_versions[MAPPER[engine]] = version

    rng = random.Random(20301201)
    for phase, (lo, hi) in windows.items():
        directory = tmp_path / phase
        quotes = directory / "quotes"
        quotes.mkdir(parents=True)
        archive = quotes / "kalshi.jsonl.gz"
        rows_total = 0
        recorder_lines = []
        with gzip.open(archive, "wt") as f:
            for index in range(MARKETS):
                opened = dp.epoch(lo) + index * 900
                # Regimes give every head both outcomes: periodic rallies (targets hit), periodic dips (adverse
                # excursions / deterioration) and flat noise. Event phase varies so time-to-target varies.
                regime, offset = ("rally", "dip", "rally", "flat")[index % 4], rng.randrange(0, 60, 5)
                drift = {"rally": .001, "dip": -.001, "flat": 0.}[regime]
                points = []
                for t in range(0, 900, 5):
                    event = (t + offset) % 60 < 20 and t > 30
                    bump = {"rally": .20, "dip": -.12, "flat": 0.}[regime] if event else 0.
                    bid = min(.60, max(.05, .30 + bump + rng.uniform(-.003, .003)))
                    ask = round(min(.64, bid + .02), 4)
                    values = {"t": t, "quote_age": .5, "ub": round(bid, 4), "ua": ask, "ubs": 10, "uas": 10,
                              "db": round(.98 - ask, 4), "da": round(1.0 - bid, 4), "dbs": 10, "das": 10}
                    points.append([values.get(col) for col in COLS])
                    if t % 10 == 0:
                        score = min(.99, max(.01, .5 + drift * 400 + rng.uniform(-.1, .1)))
                        side = {"scores": dict.fromkeys(channel_versions, round(score, 4)),
                                "engine_received_at": dict.fromkeys(channel_versions, opened + t - .5)}
                        recorder_lines.append(json.dumps({
                            "ticker": f"KXBTC15M-SYN-{phase}-{index}", "ts": opened + t,
                            "versions": channel_versions, "sides": {"UP": side, "DOWN": side}}))
                rows_total += len(points)
                print(json.dumps({"ticker": f"KXBTC15M-SYN-{phase}-{index}", "opens_at": _iso(opened),
                                  "closes_at": _iso(opened + 900), "fee_multiplier": 1, "cols": COLS,
                                  "rows": points}, separators=(",", ":")), file=f)
        _write_json(quotes / "manifest.json", {
            "since": lo, "until_exclusive": hi, "market_count": MARKETS, "kalshi_quote_rows": rows_total,
            "files": {"kalshi.jsonl.gz": {"bytes": archive.stat().st_size, "sha256": dp.sha_file(archive)}}})
        (directory / "recorder.jsonl").write_text("\n".join(recorder_lines) + "\n")
        files = {str(p.relative_to(directory)).replace("\\", "/"): {"bytes": p.stat().st_size, "sha256": dp.sha_file(p)}
                 for p in (*quotes.iterdir(), directory / "recorder.jsonl")}
        marker = _write_json(directory / "phase_manifest.json", {
            "schema": "sledgehammer-phase-export.v1", "registry_sha256": sha, "phase": phase,
            "code_commit": known["code_commit"], "since": lo, "until_exclusive": hi, "files": files})
        (directory / "DONE").write_text(marker + "\n")
    return registry, sha, windows


def test_master_v1_six_heads_run_end_to_end_on_synthetic_data(tmp_path, monkeypatch):
    registry, sha, windows = _build(tmp_path)
    for key, value in (("DATA", tmp_path), ("STATE", tmp_path / "state.json"), ("LOG", tmp_path / "log"),
                       ("PY", Path(sys.executable)), ("REGISTRY_FILE", registry), ("REGISTRY_SHA", sha),
                       ("STUDY", "master_v1")):
        monkeypatch.setattr(dp, key, value)
    monkeypatch.setenv("SLEDGEHAMMER_NO_PUSH", "1")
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

    def statuses(prefix):
        return {n: j.get("status") for n, j in dp.load_state()["jobs"].items() if n.startswith(prefix)}

    dp.tick()
    state = dp.load_state()
    failed = {n: (j.get("status"), str(j.get("error", ""))[-400:]) for n, j in state["jobs"].items()
              if j.get("status") != "DONE"}
    assert not failed, failed
    assert len(statuses("mfeat-")) == len(statuses("mlabel-")) == 12
    assert set(statuses("freeze-master-").values()) == {"DONE"} and len(statuses("freeze-master-")) == 6
    assert not (tmp_path / "results").exists()

    calendar[0] = dp.epoch(windows["prospective"][1]) + 1
    dp.tick()
    state = dp.load_state()
    failed = {n: (j.get("status"), str(j.get("error", ""))[-400:]) for n, j in state["jobs"].items()
              if j.get("status") != "DONE"}
    assert not failed, failed
    assert len(statuses("eval-master-")) == 6
    results = sorted(p for p in (tmp_path / "results").glob("master-*.json") if not p.name.endswith(".receipt.json"))
    assert [p.name for p in results] == sorted(f"master-{h}.json" for h in dp.MASTER_V1_HEADS)
    assert all(dp.receipt_path(p).exists() for p in results)
    # Freezes are terminal: a second tick re-verifies receipts and changes nothing.
    before = {p.name: dp.sha_file(p) for p in results}
    dp.tick()
    assert {p.name: dp.sha_file(p) for p in results} == before
    assert {j.get("status") for j in dp.load_state()["jobs"].values()} == {"DONE"}
