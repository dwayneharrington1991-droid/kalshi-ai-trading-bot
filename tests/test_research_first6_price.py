"""Regression fixtures for pre-freeze research evidence and chronology."""

import gzip
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_first6_price as price  # noqa: E402


def _quote(opening, seconds):
    return {"event_time": (opening + timedelta(seconds=seconds - 1)).isoformat(),
            "quote_received_at": (opening + timedelta(seconds=seconds)).isoformat(),
            "row_timestamp": (opening + timedelta(seconds=seconds)).isoformat(), "bid": 99, "ask": 101}


def _row(opening):
    candles = []
    for i in range(65, 0, -1):
        start = opening - timedelta(minutes=i)
        receipt = start + timedelta(seconds=61)
        candles.append({"start": int(start.timestamp()), "first_received_at": receipt.isoformat(),
                        "source": price.CANDLE_SOURCES[0], "close": 100 + i})
    available = (opening + timedelta(minutes=6, seconds=1)).isoformat()
    label = {"target": "first6", "outcome": "UP", "label_observed_at": available,
             "reference_open": 101, "reference_6m": 102,
             "reference_open_received_at": candles[-1]["first_received_at"],
             "reference_6m_received_at": available,
             "reference_open_source": price.CANDLE_SOURCES[0], "reference_6m_source": price.CANDLE_SOURCES[0],
             "source": "Coinbase one-minute closes (btc_candles)"}
    return {"market_id": f"KXBTC15M@{opening.isoformat()}", "opens_at": opening.isoformat(),
            "feature_cutoff": opening.isoformat(), "label": label, "candles": candles,
            "quotes": {venue: [_quote(opening, -1)] for venue in price.QUOTE_SOURCES[:2]}}


def _write(directory, row, opening, protected=None):
    archive = directory / "markets.jsonl.gz"
    with gzip.open(archive, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    manifest = directory / "MANIFEST.json"
    manifest.write_text(json.dumps({
        "schema": price.SCHEMA, "generated_at": (opening + timedelta(days=100)).isoformat(),
        "window": [opening.isoformat(), (opening + timedelta(minutes=15)).isoformat()],
        "counts": {"markets": 1}, "files": {archive.name: price._digest(archive)},
    }))
    inventory = directory / "protected.json"
    later = opening + timedelta(days=20)
    inventory.write_text(json.dumps({k: [(protected if k == "OF2" and protected else later).isoformat()]
                                     for k in price.PROTECTED_PROGRAMS}))
    return directory, price._digest(manifest), inventory, price._digest(inventory)


def test_verified_import_excludes_late_candle_and_late_quotes(tmp_path):
    opening = price.DEFAULT_SINCE
    row = _row(opening)
    row["quotes"][price.QUOTE_SOURCES[0]].append({**_quote(opening, 1), "bid": 200, "ask": 201})
    [loaded] = price.load_export(*_write(tmp_path, row, opening))
    assert loaded["y"] == 1
    assert loaded["features"]["cross_venue_mid"] == 0
    assert loaded["features"]["return_1m"] == pytest.approx(price.math.log(102 / 103))


def test_untrusted_archive_and_protected_opening_fail_before_feature_access(tmp_path):
    opening = price.DEFAULT_SINCE
    row = _row(opening)
    row.pop("candles")
    args = _write(tmp_path, row, opening, protected=opening)
    with pytest.raises(ValueError, match="protected opening"):
        price.load_export(*args)
    (tmp_path / "markets.jsonl.gz").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="archive SHA-256"):
        price.load_export(*args)


def test_invalid_label_receipt_or_direction_cannot_be_scored(tmp_path):
    opening = price.DEFAULT_SINCE
    row = _row(opening)
    row["label"]["outcome"] = "DOWN"
    with pytest.raises(ValueError, match="disagrees"):
        price.load_export(*_write(tmp_path, row, opening))
    row["label"]["outcome"] = "UP"
    row["label"]["reference_6m_received_at"] = opening.isoformat()
    with pytest.raises(ValueError, match="chronology"):
        price.load_export(*_write(tmp_path, row, opening))


def test_missing_boundary_or_conflicting_quote_is_not_imputed(tmp_path):
    opening = price.DEFAULT_SINCE
    row = _row(opening)
    quotes = row["quotes"][price.QUOTE_SOURCES[0]]
    quotes.append({**quotes[0], "ask": 102})
    [loaded] = price.load_export(*_write(tmp_path, row, opening))
    assert "coinbase_spread" not in loaded["features"]
    row["candles"].pop(-4)
    [loaded] = price.load_export(*_write(tmp_path, row, opening))
    assert loaded["features"] == {}


def test_walk_forward_uses_only_labels_received_before_each_fold():
    opening = price.DEVELOPMENT_END - timedelta(days=2)
    rows = []
    for index in range(-80, 8):
        decision = opening + timedelta(minutes=15 * index)
        observed = decision + timedelta(minutes=7) if index != -1 else opening
        rows.append({"decision_at": decision, "label_at": observed, "y": index % 2,
                     "features": {key: float((index + 2 * i) % 7)
                                  for i, key in enumerate(price.FEATURES["interactions"])}})
    report = price.evaluate(rows)
    comparison = report["candle_comparison"]
    assert comparison["folds"][0]["train"] == 79
    assert comparison["matched_scored_openings"] == 8
    assert comparison["metrics"]["normalized"]["n"] == 8
    frontier = comparison["metrics"]["normalized"]["development_coverage_frontier"]
    assert list(frontier) == [str(threshold) for threshold in price.DEVELOPMENT_THRESHOLDS]
    assert frontier["0.9"]["coverage"] <= frontier["0.55"]["coverage"]
    assert all(row["correct"] + row["wrong"] + row["wait"] == 8 for row in frontier.values())
    assert report["matched_quote_ablation"]["matched_scored_openings"] == 0
