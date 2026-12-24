"""Full automatic training lifecycle on SYNTHETIC fixtures (R90-191). No real data, no accuracy claim about markets.

Synthetic engine J predicts well on synthetic onsets; engine B is uninformative. The test checks mechanics only:
eligibility gate -> labels -> chronological fit -> holdout evaluation -> registration -> no overwrite on a second pass.
"""
import json
import research_road90_training_run as TR


def build_fixture(tmp_path, n=200):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    records = []
    for i in range(n):
        t = i * 20.0
        p_j = 0.8 if i % 2 else 0.2                         # synthetic J: tracks the synthetic onset pattern
        for eid, p in (("J", p_j), ("B", 0.6)):
            records.append({"engine": "neural", "mode": "SHADOW_RESEARCH", "tick_t": t, "output": [{
                "engine_id": eid, "probability": p, "abstain": False, "decision_t": t, "horizon_s": 15.0,
                "market_ticker": "KX-SYN", "side": "yes"}]})
    (shadow / "shadow_synth.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    yes, no = [], []
    for k in range(0, int(n * 20 + 60)):
        t = float(k)
        block = int(t // 20)
        bump = 0.03 if (block % 2 == 1 and 5 <= (t - block * 20) <= 12) else 0.0   # onset inside 15 s on odd blocks
        yes.append((t, round(0.40 + bump, 4)))
        no.append((t, round(0.60 - bump, 4)))
    series = {"KX-SYN": {"yes": yes, "no": no}}
    marker = tmp_path / "marker.json"
    marker.write_text(json.dumps({"eligible_files": ["ws_synth.jsonl.gz"]}), encoding="utf-8")
    return shadow, series, marker


def test_full_lifecycle_fits_evaluates_registers_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "J", 130.0)   # test-only registered lookbacks
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "B", 130.0)
    shadow, series, marker = build_fixture(tmp_path)
    out = tmp_path / "out"
    args = dict(ask_series_fn=lambda files: series, shadow_dir=shadow, out_dir=out, marker=marker,
                min_n=50, protected=[], worker_lock=tmp_path / "worker.lock")
    first = TR.one_run(**args)
    assert first["status"] == "fitted" and first["fitted"] is True
    reg = json.loads((out / first["registration"]).read_text(encoding="utf-8"))
    assert reg["weights"]["J"] > reg["weights"]["B"]
    ev = reg["evaluation"]
    assert ev["status"] == "evaluated" and ev["n_holdout"] > 0
    assert ev["brier_master"] < 0.1                          # synthetic fixture only; checks the mechanics
    assert ev["after_fee_profit"].startswith("not measured")
    assert len(ev["calibration"]) == 5
    second = TR.one_run(**args)
    assert second["run_id"] != first["run_id"]
    assert len(list(out.glob("registration_*.json"))) == 2   # earlier registration kept


def test_no_eligible_marker_means_no_fit_even_with_rows(tmp_path):
    shadow, series, _ = build_fixture(tmp_path)
    s = TR.one_run(ask_series_fn=lambda files: series, shadow_dir=shadow, out_dir=tmp_path / "o", protected=[],
                   marker=tmp_path / "missing.json", min_n=50, worker_lock=tmp_path / "worker.lock")
    assert s["fitted"] is False
