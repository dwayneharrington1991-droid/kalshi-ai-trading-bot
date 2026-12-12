"""Training orchestration tests with synthetic fixtures only. No real data is fitted."""
import json
import pytest
import research_road90_training as TR
import research_road90_eligibility as E


def test_empty_protected_list_refuses(tmp_path):
    f = tmp_path / "ws.jsonl"
    f.write_text("", encoding="utf-8")
    with pytest.raises(TR.TrainingRefused):
        TR.train_gate(f, [])


def test_ineligible_file_refuses(tmp_path, monkeypatch):
    f = tmp_path / "ws.jsonl"
    monkeypatch.setattr(E, "check_file", lambda p, prot: {"eligible": False, "reason": "protected_overlap"})
    with pytest.raises(TR.TrainingRefused, match="protected_overlap"):
        TR.train_gate(f, [[0, 1]])


def test_one_ineligible_file_aborts_whole_run_before_any_fit(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(E, "check_file", lambda p, prot: {"eligible": p.name == "good.jsonl", "reason": "x"})
    fit = lambda seed, files: calls.append(files) or "m"
    with pytest.raises(TR.TrainingRefused):
        TR.run_training(fit, [tmp_path / "good.jsonl", tmp_path / "bad.jsonl"], [[0, 1]], 7, tmp_path)
    assert calls == []


def test_seeded_run_writes_checkpoint_with_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "check_file", lambda p, prot: {"eligible": True, "reason": None})
    out = TR.run_training(lambda seed, files: f"model-{seed}", [tmp_path / "a.jsonl"], [[0, 1]], 42, tmp_path)
    assert out["status"] == "fitted" and out["model"] == "model-42"
    ck = json.loads((tmp_path / "checkpoint_seed42.json").read_text(encoding="utf-8"))
    assert ck["seed"] == 42 and len(out["checkpoint_sha256"]) == 64
    assert not (tmp_path / "checkpoint_seed42.json.tmp").exists()


def test_same_seed_gives_same_numpy_state(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(E, "check_file", lambda p, prot: {"eligible": True, "reason": None})
    def fit(seed, files):
        return float(np.random.rand())
    a = TR.run_training(fit, [tmp_path / "a.jsonl"], [[0, 1]], 3, tmp_path)["model"]
    b = TR.run_training(fit, [tmp_path / "a.jsonl"], [[0, 1]], 3, tmp_path)["model"]
    assert a == b
