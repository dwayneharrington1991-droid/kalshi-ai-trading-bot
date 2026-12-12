"""Longer training run gates (R90-190): no marker -> nothing; marker but no labelled rows -> awaiting_data."""
import json
import research_road90_training_run as TR


def test_no_marker_does_nothing(tmp_path):
    s = TR.one_run(shadow_dir=tmp_path, out_dir=tmp_path / "out", marker=tmp_path / "absent.json")
    assert s["fitted"] is False and s["status"] == "awaiting_data"


def test_eligible_marker_without_labelled_rows_reports_awaiting_data(tmp_path):
    marker = tmp_path / "m.json"
    marker.write_text(json.dumps({"eligible_files": ["ws_x.jsonl.gz"]}), encoding="utf-8")
    s = TR.one_run(ask_series_fn=lambda files: {}, shadow_dir=tmp_path, out_dir=tmp_path / "out", marker=marker)
    assert s["fitted"] is False and s["status"] == "awaiting_data"


def test_rows_inside_protected_windows_are_excluded_and_missing_file_fails_closed():
    rows = [{"t": 5.0}, {"t": 50.0}, {"t": 500.0}]
    kept = TR.exclude_protected(rows, [(40.0, 60.0)])
    assert [r["t"] for r in kept] == [5.0, 500.0]
    assert TR.exclude_protected(rows, None) == []
