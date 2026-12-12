"""Tests for the price-increment and liquidity audit. Synthetic recordings in a temporary directory."""
import gzip
import json

import research_road90_price_audit as A


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _snap(t, yes, no):
    return {"received_at": t, "type": "orderbook_snapshot", "msg": {"yes_dollars_fp": yes, "no_dollars_fp": no, "clock": 1}}


def test_tick_is_the_smallest_observed_gap_in_the_band(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.3900", "100"], ["0.4000", "50"], ["0.4100", "20"]], [["0.5800", "30"]])])
    res = A.audit([f])
    assert res["tick_by_band"][str((0.3, 0.7))]["min_observed_gap"] == 0.01


def test_sub_cent_levels_are_seen_and_reduce_the_tick(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.4000", "50"], ["0.4010", "20"]], [["0.5900", "30"]])])
    res = A.audit([f])
    assert res["tick_by_band"][str((0.3, 0.7))]["min_observed_gap"] == 0.001


def test_threshold_below_the_tick_is_not_supported(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.4000", "50"], ["0.4100", "20"]], [["0.5900", "300"]])])
    res = A.audit([f])
    row = next(r for r in res["thresholds"] if r["reference"] == 0.40 and r["pct"] == 0.1)
    assert row["supported"] is False and any("below observed tick" in x for x in row["reasons"])


def test_shallow_depth_is_not_supported_even_when_tick_fits(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.4000", "2"], ["0.4100", "1"]], [["0.5900", "3"]])])
    res = A.audit([f])
    row = next(r for r in res["thresholds"] if r["reference"] == 0.40 and r["pct"] == 10)
    assert row["supported"] is False and any("depth" in x for x in row["reasons"])


def test_deep_book_supports_a_coarse_threshold(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.4000", "500"], ["0.4100", "400"]], [["0.5900", "600"]])])
    res = A.audit([f])
    row = next(r for r in res["thresholds"] if r["reference"] == 0.40 and r["pct"] == 10)
    assert row["supported"] is True


def test_invalid_book_is_not_used_for_depth(tmp_path):
    f = tmp_path / "r.jsonl"
    _write(f, [_snap(1.0, [["0.4000", "500"]], [["0.5900", "600"]]),
               {"received_at": 2.0, "type": "gap_invalidated", "msg": {}}])
    res = A.audit([f])
    assert res["valid_states_used"] == 1
