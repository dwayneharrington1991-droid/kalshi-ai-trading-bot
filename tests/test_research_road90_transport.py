"""Research transport: dry-run default writes locally; live refused; flags enforced; no HTTP client imported."""
import json
import pytest
import research_road90_transport as T

GOOD = {"research_only": True, "alert": False, "order": False, "kind": "RESEARCH"}


def test_default_mode_is_dry_run(tmp_path):
    t = T.Transport(outbox=tmp_path / "o.jsonl")
    assert t.mode == "dry_run"
    assert t.send(GOOD) == "dry_run_written"
    assert json.loads((tmp_path / "o.jsonl").read_text().strip()) == GOOD


def test_live_mode_is_refused(tmp_path):
    t = T.Transport(mode="live", outbox=tmp_path / "o.jsonl")
    with pytest.raises(T.NotConfigured):
        t.send(GOOD)
    assert not (tmp_path / "o.jsonl").exists()


@pytest.mark.parametrize("bad", [
    {"research_only": False, "alert": False, "order": False},
    {"research_only": True, "alert": True, "order": False},
    {"research_only": True, "alert": False, "order": True},
    {"alert": False, "order": False},
])
def test_non_research_records_are_refused_before_any_write(tmp_path, bad):
    t = T.Transport(outbox=tmp_path / "o.jsonl")
    with pytest.raises(T.RefusedRecord):
        t.send(bad)
    assert not (tmp_path / "o.jsonl").exists()


def test_module_has_no_network_or_credential_access():
    import inspect
    src = inspect.getsource(T)
    for banned in ("urllib", "requests", "http.client", "api.telegram", "alerts.env", "socket"):
        assert banned not in src
