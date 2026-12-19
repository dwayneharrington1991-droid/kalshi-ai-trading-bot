"""Neural shadow wiring tests (R90-209): fake runner, no checkpoints needed."""
import json
import pytest
import research_road90_neural_shadow as NS
import research_road90_shadow as SH


def fake_runner(paths, ticker, t):
    return {"research_only": True, "alert": False, "order": False, "decision_t": t,
            "outputs": [{"engine_id": "C", "engine_version": "fake", "probability": 0.5, "decision_t": t}]}


def test_tick_fn_passes_decision_time_and_returns_outputs():
    fn = NS.make_tick_fn(["x.jsonl.gz"], "KXBTC15M-T", runner=fake_runner)
    out = fn({"t": 123.0})
    assert out[0]["decision_t"] == 123.0


def test_runner_without_research_flags_is_refused():
    def bad(paths, ticker, t):
        return {"research_only": True, "alert": True, "order": False, "outputs": []}
    fn = NS.make_tick_fn([], "KXBTC15M-T", runner=bad)
    with pytest.raises(ValueError):
        fn({"t": 1.0})


def test_shadow_log_records_no_orders_or_alerts(tmp_path):
    log = tmp_path / "shadow.jsonl"
    fn = NS.make_tick_fn([], "KXBTC15M-T", runner=fake_runner)
    res = SH.run_shadow([{"t": 1.0}, {"t": 2.0}], {"neural": fn}, log)
    assert res["orders"] == 0 and res["alerts"] == 0
    lines = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 and all(l["mode"] == "SHADOW_RESEARCH" for l in lines)


def test_one_failing_engine_does_not_stop_the_others(tmp_path):
    def boom(tick):
        raise RuntimeError("model exploded")

    log = tmp_path / "iso.jsonl"
    res = SH.run_shadow([{"t": 1.0}, {"t": 2.0}], {"bad": boom, "good": fake_runner_out}, log)
    assert res["engine_errors"] == 2 and res["records"] == 4
    rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    bad = [r for r in rows if r["engine"] == "bad"]
    good = [r for r in rows if r["engine"] == "good"]
    assert all(r["output"]["status"] == "engine_error" and r["output"]["error"] == "RuntimeError" for r in bad)
    assert len(good) == 2 and all("status" not in r["output"] or r["output"]["status"] != "engine_error" for r in good)


def fake_runner_out(tick):
    return {"ok": True}
