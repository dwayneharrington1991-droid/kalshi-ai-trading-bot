from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from research_joint_temporal_ablation import align, compare  # noqa: E402


def test_derived_feature_packet_refuses_future_inputs_and_keeps_missing_distinct():
    docs = {"flow": {"code_sha256": "pin", "units": "BTC"}}
    key = ("SYNTH", "DOWN", 100)
    data = {"identities": [key, ("SYNTH", "UP", 100)]}
    element = {"received_at": 99, "latest_input_at": 98,
               "values": {"executed_pressure_acceleration": 0., "cvd_price_divergence": .2}}
    packet = {"schema": "temporal-causal-features.v1", "registry_sha256": "study", "phase": "fit", "producers": docs,
              "rows": [{"ticker": key[0], "side": key[1], "decision_at": key[2], "families": {"flow": element}}]}
    values, counts = align(data, packet, "study", "fit", docs)
    np.testing.assert_equal(values["flow"], [[0., .2], [np.nan, np.nan]])
    assert counts == {"flow": 1}
    element["latest_input_at"] = 102
    values, counts = align(data, packet, "study", "fit", docs)
    assert np.isnan(values["flow"]).all() and counts == {}
    packet["rows"].append(packet["rows"][0])
    with pytest.raises(ValueError, match="repeated"):
        align(data, packet, "study", "fit", docs)


def test_feature_comparisons_use_the_same_covered_markets():
    def cohort(prefix):
        return {"markets": [f"{prefix}{i}" for i in range(31)], "y": np.full((31, 4), .4),
                "x": np.ones((31, 7, 6)), "quotes": np.full((31, 2), .3)}
    fit = cohort("a")
    cal = cohort("b")
    book = np.ones((31, 2))
    book[0] = np.nan
    reports = compare(fit, cal, {"flow": book}, {"flow": book})
    assert reports[60]["calibration_observed_rows"] == 30
    assert reports[60]["calibration_opportunities"] == 31
    assert reports[60]["errors"]["quote_only"]["mae"] == pytest.approx(0.)
    book[1] = np.nan
    assert compare(fit, cal, {"flow": book}, {"flow": book})[60]["status"] == "INSUFFICIENT_COMMON_SUPPORT"
