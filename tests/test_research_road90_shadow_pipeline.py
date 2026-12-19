"""Combined shadow pipeline tests (R90-183): one run ID, every component writes, abstentions explicit, no overwrite."""
import json
import numpy as np
import pytest
import research_road90_shadow_pipeline as SP


def lv(bid, ask):
    levels = np.zeros((10, 4))
    levels[0] = [bid, 1.0, ask, 1.0]
    return levels


def fake_snapshot(paths, ticker, t):
    return [(0.0, lv(0.40, 0.42)), (1.0, lv(0.44, 0.46))], 0


def fake_forecaster(values, steps):
    n = int(steps)
    return {"model": "tirex", "abstain": False, "abstain_reason": None, "horizon": n,
            "median": [0.5] * n, "quantiles": [[0.4, 0.5, 0.6] for _ in range(n)]}


def fake_neural(paths, ticker, t):
    return {"research_only": True, "alert": False, "order": False, "outputs": [
        {"engine_id": "C", "engine_version": "fake", "probability": 0.5, "abstain": False}]}


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(SP.PS.INR, "snapshot", fake_snapshot)
    return monkeypatch


def test_pipeline_runs_every_component_under_one_run_id(tmp_path, patched):
    m = SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}, {"t": 11.0}], {"tirex": fake_forecaster},
                        run_id="RUN-A", out_dir=tmp_path, neural_runner=fake_neural, length=8)
    assert m["run_id"] == "RUN-A" and m["orders"] == 0 and m["alerts"] == 0
    rows = [json.loads(l) for l in (tmp_path / "shadow_RUN-A.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2 * len(m["components"])
    assert {r["engine"] for r in rows} == set(m["components"])


def test_unconnected_components_are_listed_not_silently_absent(tmp_path, patched):
    m = SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}], {}, run_id="RUN-B", out_dir=tmp_path,
                        neural_runner=fake_neural, length=8)
    assert any(x.startswith("SELL forecasting") for x in m["not_connected"])
    assert any(x.startswith("FLIP forecasting") for x in m["not_connected"])
    assert "sell_watch" in m["components"] and "flip_advance" in m["components"]


def test_engine_j_and_master_abstain_explicitly(tmp_path, patched):
    SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}], {}, run_id="RUN-C", out_dir=tmp_path,
                    neural_runner=fake_neural, length=8)
    rows = {json.loads(l)["engine"]: json.loads(l)["output"]
            for l in (tmp_path / "shadow_RUN-C.jsonl").read_text(encoding="utf-8").splitlines()}
    assert rows["engine_j"]["abstain"] is True and rows["engine_j"]["abstain_reason"] == "model_not_fitted"
    assert rows["master"]["abstain"] is True and rows["master"]["abstain_reason"] == "no_fitted_weights"


def test_existing_run_log_is_never_overwritten(tmp_path, patched):
    SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}], {}, run_id="RUN-D", out_dir=tmp_path,
                    neural_runner=fake_neural, length=8)
    with pytest.raises(FileExistsError):
        SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}], {}, run_id="RUN-D", out_dir=tmp_path,
                        neural_runner=fake_neural, length=8)


def test_flip_reports_awaiting_data_and_sell_is_monitor_only(tmp_path, patched):
    SP.run_pipeline([], "KXBTC15M-T", [{"t": 10.0}], {}, run_id="RUN-E", out_dir=tmp_path,
                    neural_runner=fake_neural, length=8)
    rows = {json.loads(l)["engine"]: json.loads(l)["output"]
            for l in (tmp_path / "shadow_RUN-E.jsonl").read_text(encoding="utf-8").splitlines()}
    assert rows["flip_advance"]["status"] == "awaiting_data" and rows["flip_advance"]["scores"] is None
    assert rows["sell_watch"]["manual_only"] is True and rows["sell_watch"]["research_only"] is True
    assert "order" not in rows["sell_watch"]
