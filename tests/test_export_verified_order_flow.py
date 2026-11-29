"""Versioned export checks with synthetic capture and frozen protocol fixtures."""

import hashlib
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_of2_export import T0, _db, ex2
from export_verified_order_flow import SCHEMA, export
from research_order_flow_value import PROTECTED_PROGRAMS
from tests.test_research_trade_windows import _capture

OPENING = datetime(2026, 12, 5, 1, tzinfo=timezone.utc)


def _write(path, value):
    data = (json.dumps(value) + "\n").encode()
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


def _input(target="opening_final", offset=0):
    cutoff = OPENING + timedelta(seconds=offset)
    snapshot = {"quality": "VERIFIED", "received_at": cutoff.isoformat(),
                "event_at": (cutoff - timedelta(seconds=1)).isoformat(), "values": {"feature": 1}}
    captures = _capture(cutoff)
    for capture in captures.values():
        capture["coverage"] = [
            {"session_id": "session-1", "gap_free": True,
             "from": (cutoff - timedelta(seconds=start)).isoformat(),
             "through": (cutoff - timedelta(seconds=end)).isoformat(),
             "received_at": (cutoff - timedelta(seconds=end)).isoformat()}
            for start, end in ((300, 120), (120, 0))]
        capture["channel"] = "trades"
    row = {"schema": SCHEMA, "market_id": "KX-NEW", "target": target, "opens_at": OPENING.isoformat(),
           "decision_at": cutoff.isoformat(), "baseline_generated_at": cutoff.isoformat(),
           "baseline_probability": .63, "baseline_call": "UP", "baseline_model_version": "previous",
           "label": "UP", "label_origin": "official_kalshi",
           "label_observed_at": (OPENING + timedelta(minutes=16)).isoformat(),
           "families": {"price": snapshot, "walls": deepcopy(snapshot),
                        "trades": {"values": {"legacy": 999}}}, "trade_captures": captures}
    if target == "first6":
        row["label_origin"] = "verified_btc_reference"
        row["btc_reference"] = {"source": "Coinbase BTC-USD", "open": {
            "reference_at": OPENING.isoformat(), "received_at": OPENING.isoformat(), "price": 60000,
        }, "minute6": {
            "reference_at": (OPENING + timedelta(minutes=6)).isoformat(),
            "received_at": (OPENING + timedelta(minutes=6, seconds=1)).isoformat(), "price": 60010,
        }}
    spec = {"target": target, "competition": True, "threshold": .55, "min_train": 60, "l2": 10,
            "eval_start": "2026-12-06T00:00:00Z", "eval_end": "2026-12-07T00:00:00Z",
            "flow_max_age_s": 15, "trade_lookback_s": 300,
            "candidates": {"price_only": ["price.feature"], "price_walls": ["price.feature", "walls.feature"],
                           "price_walls_trades": ["price.feature", "walls.feature", "trades.coinbase_buy_1s"]},
            "isolated_capture": {"registered_at": "2026-12-03T00:00:00Z", "starts_at": "2026-12-05T00:00:00Z",
                                 "protected_market_ids": {name: ["KX-" + name] for name in PROTECTED_PROGRAMS},
                                 "protected_openings": {name: ["2026-12-05T02:00:00Z"] for name in PROTECTED_PROGRAMS}}}
    return row, spec


def _run(path, row, spec):
    destination = path / "new"
    brief = export(*_write(path / "raw", row), *_write(path / "spec", spec), destination)
    data = (destination / "records.jsonl").read_bytes()
    assert hashlib.sha256(data).hexdigest() == brief["records_sha256"]
    assert destination.stat().st_mode & 0o777 == 0o700
    return brief, json.loads(data)


@pytest.mark.parametrize(("target", "offset"), [("first6", 0), ("opening_final", 0), ("minute6_final", 367)])
def test_export_validates_and_builds_raw_features_for_each_target(tmp_path, target, offset):
    brief, exported = _run(tmp_path, *_input(target, offset))
    assert brief["missing_families"] == {}
    assert exported["families"]["trades"]["values"]["coinbase_buy_1s"] == .6
    assert exported["families"]["trades"]["values"]["coinbase_sell_300s"] == 1.4
    assert "trade_captures" not in exported


def test_frozen_bucket_gap_and_timestamp_proxy_cannot_supply_executions(tmp_path):
    old = tmp_path / "legacy.db"
    _db(old)
    # The latest second is actually missing. The archived OF2 295-row rule accepts it.
    with closing(sqlite3.connect(old)) as db:
        db.execute("DELETE FROM book_seconds WHERE ts=? AND venue='coinbase'", (T0 + 350,))
        db.commit()
    legacy = ex2.Flow(old)
    try:
        fams, _ = legacy.families(datetime.fromtimestamp(T0 + 350.5, timezone.utc))
    finally:
        legacy.db.close()
    assert fams["flow"]["values"]["coinbase_buy_1s"] == 0
    assert fams["flow"]["event_at"] == fams["flow"]["received_at"]
    row, spec = _input()
    del row["trade_captures"]["coinbase"]["coverage"][0]
    row["families"]["trades"] = fams["flow"]
    brief, exported = _run(tmp_path, row, spec)
    assert brief["opportunities"] == 1 and brief["missing_families"] == {"trades": 1}
    assert "trades" not in exported["families"]


def test_reconnect_and_late_checkpoint_do_not_prove_coverage(tmp_path):
    row, spec = _input()
    row["trade_captures"]["coinbase"]["coverage"][1]["session_id"] = "reconnected"
    row["trade_captures"]["kraken"]["coverage"][1]["received_at"] = (OPENING + timedelta(seconds=1)).isoformat()
    brief, _ = _run(tmp_path, row, spec)
    assert brief["missing_families"] == {"trades": 1}


@pytest.mark.parametrize(("target", "offset"), [("first6", 10), ("minute6_final", 368)])
def test_no_export_for_delayed_cutoff(tmp_path, target, offset):
    row, spec = _input(target, offset)
    with pytest.raises(ValueError, match="outside the registered or target cutoff"):
        _run(tmp_path, row, spec)
    assert not (tmp_path / "new").exists()


def test_conflicting_execution_outside_window_is_rejected_before_export(tmp_path):
    row, spec = _input()
    capture = row["trade_captures"]["coinbase"]
    conflicting = dict(capture["trades"][0], event_at=(OPENING - timedelta(seconds=301)).isoformat())
    capture["trades"].append(conflicting)
    with pytest.raises(ValueError, match="conflicting duplicate execution"):
        _run(tmp_path, row, spec)


def test_export_reuses_label_gate_and_rejects_overlap_before_feature_parsing(tmp_path):
    row, spec = _input()
    row["label_origin"] = "unverified"
    with pytest.raises(ValueError, match="verified source"):
        _run(tmp_path, row, spec)
    spec["isolated_capture"]["protected_openings"]["OF2"] = [OPENING.isoformat()]
    row.pop("families")
    with pytest.raises(ValueError, match="overlaps a protected"):
        _run(tmp_path, row, spec)
