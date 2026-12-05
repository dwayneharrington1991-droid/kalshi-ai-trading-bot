"""Synthetic cutoff and fit-isolation regressions. No market performance claims."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_opening_sequence as study  # noqa: E402

OPENING = datetime(2026, 12, 9, tzinfo=timezone.utc)


def _tick(opening, offset, receipt=None, price=60000):
    return {"event_id": str(offset), "event_at": (opening + timedelta(seconds=offset)).isoformat(),
            "received_at": (opening + timedelta(seconds=offset if receipt is None else receipt)).isoformat(),
            "price": price}


def _spec():
    return {"schema": study.STUDY, "registered_at": (OPENING - timedelta(days=2)).isoformat(),
            "starts_at": OPENING.isoformat(), "calibrate_at": (OPENING + timedelta(days=2)).isoformat(),
            "test_at": (OPENING + timedelta(days=3)).isoformat(), "ends_at": (OPENING + timedelta(days=5)).isoformat(),
            "protected": {name: [{"market_id": name, "opens_at": (OPENING - timedelta(days=3)).isoformat()}]
                          for name in study.FREEZES}}


def _record():
    return {"market_id": "KXBTC-EXAMPLE", "opens_at": OPENING.isoformat(), "target": "opening_final",
            "label": "UP", "label_origin": "official_kalshi",
            "label_observed_at": (OPENING + timedelta(seconds=901)).isoformat(),
            "coinbase_spot": {"venue": "coinbase", "product": "BTC-USD",
                              "ticks": [_tick(OPENING, i, price=60000 + i) for i in range(-180, 0)]}}


def test_late_or_at_open_prices_cannot_change_an_opening_sequence():
    ticks = _record()["coinbase_spot"]["ticks"]
    before = study.log_path(ticks, OPENING)
    ticks += [_tick(OPENING, 0, price=1), _tick(OPENING, -2, receipt=0, price=1)]
    np.testing.assert_array_equal(study.log_path(reversed(ticks), OPENING), before)
    assert len(before) == 180


def test_arriving_late_cannot_backfill_an_earlier_second_or_create_stale_rows():
    ticks = [_tick(OPENING, i, receipt=i + 1) for i in range(-180, 0)]
    assert study.log_path(ticks, OPENING) is None
    ticks.insert(0, _tick(OPENING, -181))
    assert len(study.log_path(ticks, OPENING)) == 180
    assert study.log_path(ticks[:8] + ticks[12:], OPENING) is None


def test_duplicate_and_impossible_clock_are_rejected():
    ticks = _record()["coinbase_spot"]["ticks"]
    with pytest.raises(ValueError, match="conflicting duplicate"):
        study.log_path(ticks + [_tick(OPENING, -1, price=1)], OPENING)
    with pytest.raises(ValueError, match="event follows"):
        study.log_path(ticks + [_tick(OPENING, -2, receipt=-3)], OPENING)


def test_reserved_alias_is_rejected_before_label_or_features_are_read():
    raw = _spec()
    raw["protected"]["OF3"] = [{"market_id": "another-name", "opens_at": OPENING.isoformat()}]
    spec = study._spec(json.dumps(raw))
    with pytest.raises(ValueError, match="overlaps a protected"):
        study._load([json.dumps({"market_id": "unrelated-alias", "opens_at": OPENING.isoformat()})], spec)
    del raw["protected"]["CAND2"]
    with pytest.raises(ValueError, match="missing protected"):
        study._spec(json.dumps(raw))


def test_cross_assets_and_market_probability_cannot_change_btc_features():
    spec = study._spec(json.dumps(_spec()))
    raw = _record()
    [control] = study._load([json.dumps(raw)], spec)
    raw["benchmarks"] = {"KALSHI": {"latest_input_at": OPENING.isoformat(), "locked_at": OPENING.isoformat(),
                                    "p_up": .98}}
    raw["cross_assets"] = {asset: {"venue": "coinbase", "product": f"{asset}-USD",
                                  "ticks": [_tick(OPENING, i, price=200 + i) for i in range(-180, 0)]}
                           for asset in ("ETH", "SOL")}
    [augmented] = study._load([json.dumps(raw)], spec)
    assert augmented["benchmarks"] == {"KALSHI": (.98, None, None)}
    assert len(augmented["features"]["cross_asset"]) == len(control["features"]["causal_filters"]) + 8
    for key in control["features"]:
        np.testing.assert_array_equal(control["features"][key], augmented["features"][key])
    raw["benchmarks"]["KALSHI"]["locked_at"] = (OPENING + timedelta(seconds=1)).isoformat()
    raw["cross_assets"]["ETH"]["ticks"] = []
    [excluded] = study._load([json.dumps(raw)], spec)
    assert not excluded["benchmarks"] and "cross_asset" not in excluded["features"]


def test_omissions_fail_a_complete_cohort_and_missing_labels_remain_opportunities():
    spec = study._spec(json.dumps(_spec()))
    raw = _record()
    raw.update({"label": None, "missing_label_reason": "UNSETTLED"})
    [listed] = study._load([json.dumps(raw)], spec)
    assert listed["y"] is None
    assert not listed["features"]
    with pytest.raises(ValueError, match="missing quarter-hour opportunity"):
        study._load([json.dumps(raw)], spec, complete=True)


def test_assessment_labels_do_not_enter_fit_or_calibration(monkeypatch):
    spec = study._spec(json.dumps(_spec()))
    rng = np.random.default_rng(2)
    rows = []
    for index in range(5 * 96):
        time = OPENING + timedelta(minutes=15 * index)
        y = index % 2
        x = rng.normal(0, .0002, 180) + (y - .5) / 5000
        features = study._features(np.cumsum(x))
        rows.append({"time": time, "y": y, "label_at": time + timedelta(minutes=16), "features": features,
                     "benchmarks": {"IND1": (.7, "WAIT", "spec-v1")}})
    seen = []
    train = study._model
    calibrate = study._calibrate

    def fit_guard(fit, key):
        assert all(row["label_at"] < spec[1] for row in fit)
        seen.append(key)
        return train(fit, key)

    def calibration_guard(model, cal):
        assert all(row["time"] >= spec[1] and row["label_at"] < spec[2] for row in cal)
        return calibrate(model, cal)

    monkeypatch.setattr(study, "_model", fit_guard)
    monkeypatch.setattr(study, "_calibrate", calibration_guard)
    rows[-1]["features"] = {}
    report = study.evaluate(rows, spec)
    assert report["status"] == "RESEARCH_ONLY" and len(seen) == 3
    assert report["counts"] == {"fit": 191, "calibration": 95, "test": 191, "test_opportunities": 192,
                                "test_missing_label": 0, "test_missing_sequence": 1}
    assert report["matched_benchmarks"]["IND1"]["matched"] == 191
    assert report["matched_benchmarks"]["IND1"]["market_or_incumbent_probability"]["wait"] == 191
    assert report["metrics"]["consensus"]["coverage"] <= report["metrics"]["fixed_average"]["coverage"]
    assert report["paired_brier_vs_momentum"]["causal_filters"]["block_bootstrap_ci95"] is None
