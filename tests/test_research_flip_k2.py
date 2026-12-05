import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_flip_k2 as study  # noqa: E402


def snapshots(markets):
    rows = []
    for i in range(markets):
        outcome = i % 2
        for tau in (120, 90, 60, 30, 15):
            rows.append({
                "ticker": f"market-{i}", "close": float(i * 900), "tau": tau, "y": outcome,
                "kalshi": .45, "flipg": .55,
                "x": [(-1.0 if outcome == 0 else 1.0), tau / 120, .1],
            })
    return rows


def test_k2_uses_distinct_chronological_train_calibration_and_validation_markets():
    result = study.evaluate(snapshots(40))

    assert result["status"] == "RESEARCH_ONLY"
    assert result["train_markets"] == 24
    assert result["calibration_markets"] == 8
    assert result["val_markets"] == 8
    assert result["calibration_status"] == "CALIBRATED"
    assert result["val_brier"]["flip_k2_raw"] is not None
    assert result["val_brier"]["flip_k2_calibrated"] is not None
    assert result["calibrated_minus_kalshi_ci95_markets"] is not None
    assert result["calibrated_reliability"]


def test_k2_does_not_claim_calibration_when_calibration_slice_is_too_small():
    result = study.evaluate(snapshots(15))

    assert result["status"] == "RESEARCH_ONLY"
    assert result["calibration_status"] == "UNCALIBRATED"
    assert result["val_brier"]["flip_k2_calibrated"] is None
    assert result["calibrated_minus_kalshi_ci95_markets"] is None
    assert result["calibrated_reliability"] is None


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("leader", "SIDEWAYS", "invalid leader"),
        ("official_flip", 2, "invalid settlement label"),
        ("p_flip", float("nan"), "invalid FLIP-G probability"),
        ("tau", 10, "invalid checkpoint"),
    ],
)
def test_k2_rejects_malformed_snapshot_fields(field, value, message):
    row = {"leader": "UP", "official_flip": 1, "p_flip": .2, "tau": 120}
    row[field] = value

    with pytest.raises(ValueError, match=message):
        study.validate_model_row(row)
