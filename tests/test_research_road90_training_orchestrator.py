"""Training orchestration gates (R90-188): no fit without eligible data; unique run files; no overwrite."""
import json
import research_road90_training_orchestrator as TO


def test_not_eligible_writes_awaiting_data_and_fits_nothing(tmp_path):
    called = {"fit": 0}

    def fit(rows):
        called["fit"] += 1
        return {"status": "fitted"}

    s = TO.run_once(lambda: False, lambda: [], fit, tmp_path)
    assert s["status"] == "awaiting_data" and s["fitted"] is False
    assert called["fit"] == 0
    assert (tmp_path / f"status_{s['run_id']}.json").exists()


def test_eligible_fits_and_writes_a_registration_under_a_unique_run(tmp_path):
    s = TO.run_once(lambda: True, lambda: [1, 2], lambda rows: {"status": "fitted", "weights": {}}, tmp_path)
    assert s["fitted"] is True
    reg = json.loads((tmp_path / s["registration"]).read_text(encoding="utf-8"))
    assert reg["status"] == "fitted"


def test_two_passes_never_share_files(tmp_path):
    a = TO.run_once(lambda: False, lambda: [], lambda r: {}, tmp_path)
    b = TO.run_once(lambda: False, lambda: [], lambda r: {}, tmp_path)
    assert a["run_id"] != b["run_id"]
    assert len(list(tmp_path.glob("status_*.json"))) == 2
