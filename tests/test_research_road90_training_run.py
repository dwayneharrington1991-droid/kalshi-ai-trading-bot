"""Longer training run gates (R90-190): no marker -> nothing; marker but no labelled rows -> awaiting_data."""
import json
import research_road90_training_run as TR


def test_no_marker_does_nothing(tmp_path):
    s = TR.one_run(shadow_dir=tmp_path, out_dir=tmp_path / "out", marker=tmp_path / "absent.json",
                   worker_lock=tmp_path / "worker.lock")
    assert s["fitted"] is False and s["status"] == "awaiting_data"


def test_eligible_marker_without_labelled_rows_reports_awaiting_data(tmp_path):
    marker = tmp_path / "m.json"
    marker.write_text(json.dumps({"eligible_files": ["ws_x.jsonl.gz"]}), encoding="utf-8")
    s = TR.one_run(ask_series_fn=lambda files: {}, shadow_dir=tmp_path, out_dir=tmp_path / "out", marker=marker, worker_lock=tmp_path / "worker.lock")
    assert s["fitted"] is False and s["status"] == "awaiting_data"


def test_rows_inside_protected_windows_are_excluded_and_missing_file_fails_closed(monkeypatch):
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "J", 130.0)
    rows = [{"t": 5.0, "engine_id": "J", "horizon_s": 120.0}, {"t": 50.0, "engine_id": "J", "horizon_s": 15.0},
            {"t": 500.0, "engine_id": "J", "horizon_s": 15.0}]
    kept = TR.exclude_protected(rows, [(40.0, 60.0)])
    # t=5's outcome window [5, 125] overlaps (40, 60); t=50 is inside it
    assert [r["t"] for r in kept] == [500.0]
    assert TR.exclude_protected(rows, None) == []


def test_context_and_outcome_windows_must_also_be_clear(monkeypatch):
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "E", 130.0)
    # decision at 10 s is clear of a protected window starting at 200 s, but its outcome window (10..130 s) reaches
    # into 200 s only if the window starts earlier; here the window [150, 400] touches the feature context of t=200
    assert TR.row_windows_clear(10.0, [(150.0, 400.0)], engine_id="E", horizon_s=120.0) is True
    # outcome window of t=100 is [100, 220]: it overlaps a protected window starting at 200
    assert TR.row_windows_clear(100.0, [(200.0, 400.0)], engine_id="E", horizon_s=120.0) is False
    # feature context of t=300 is [170, 300]: it overlaps a protected window ending at 180
    assert TR.row_windows_clear(300.0, [(100.0, 180.0)], engine_id="E", horizon_s=120.0) is False


def test_window_uses_row_horizon_and_engine_lookback(monkeypatch):
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "LONG", 400.0)
    monkeypatch.setitem(TR.CONTEXT_BY_ENGINE, "SHORT", 130.0)
    # a 300 s horizon reaches a protected window at 250 s
    assert TR.row_windows_clear(100.0, [(250.0, 260.0)], engine_id="SHORT", horizon_s=300.0) is False
    assert TR.row_windows_clear(100.0, [(250.0, 260.0)], engine_id="SHORT", horizon_s=15.0) is True
    # the longer declared lookback reaches a window ending at -50 s; the shorter one does not
    assert TR.row_windows_clear(100.0, [(-200.0, -50.0)], engine_id="LONG", horizon_s=15.0) is False
    assert TR.row_windows_clear(100.0, [(-200.0, -50.0)], engine_id="SHORT", horizon_s=15.0) is True


def test_unregistered_engine_or_missing_horizon_fails_closed():
    assert TR.row_windows_clear(100.0, [], engine_id="NOT_REGISTERED", horizon_s=15.0) is False
    assert TR.row_windows_clear(100.0, [], engine_id="J", horizon_s=None) is False


def test_registered_lookbacks_match_the_code():
    # engine D reads 300 s of history: a protected window at (-150, -100) lies inside its context for t=100
    assert TR.CONTEXT_BY_ENGINE["D"] == 300.0
    assert TR.row_windows_clear(100.0, [(-150.0, -100.0)], engine_id="D", horizon_s=15.0) is False
    # engine J reads 75 s: the same window at (-150, -100) is outside its context for t=100
    assert TR.CONTEXT_BY_ENGINE["J"] == 75.0
    assert TR.row_windows_clear(100.0, [(-150.0, -100.0)], engine_id="J", horizon_s=15.0) is True
    # engine C is not registered and must fail closed
    assert "C" not in TR.CONTEXT_BY_ENGINE
    assert TR.row_windows_clear(100.0, [], engine_id="C", horizon_s=15.0) is False
