from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_shadow_parity as parity  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


@pytest.fixture
def packets():
    spec = {"delay": 5, "decision_offsets": [90, 450], "feature_names": ["bid", "stale"],
            "model_sha256": "a" * 64, "feature_protocol_sha256": "b" * 64}
    plan = Registry("cohort-pin", {"calibration": (0, 900)}, 0)
    base = {"ticker": "KXBTC15M-A", "open": 0, "decision": 90, "horizon": 240, "side": "UP",
            "target": .75, "published": 91, "latest_feature_receipt": 90., "quote_receipt": 89.,
            "ask": .40, "bid": .39, "ask_size": 1, "bid_size": 2, "features": {"bid": .39, "stale": False},
            "target_probability": .55, "expected_net": .03,
            **{k: spec[k] for k in ("delay", "model_sha256", "feature_protocol_sha256")}}
    shadow = {"schema": "road90-shadow-parity.v1", "registry_sha256": plan.digest, "phase": "calibration",
              "source": "shadow", "rows": [base]}
    replay = deepcopy(shadow)
    replay["source"] = "replay"
    return shadow, replay, plan, spec


def test_shadow_replay_parity_and_duplicate_detection(packets):
    shadow, replay, plan, spec = packets
    assert parity.audit(*packets)["predictions"] == 1
    shadow["rows"].append(deepcopy(shadow["rows"][0]))
    with pytest.raises(ValueError, match="duplicate"):
        parity.audit(shadow, replay, plan, spec)


@pytest.mark.parametrize("key,value,error", [
    ("quote_receipt", 60, "stale"), ("latest_feature_receipt", 91, "future"),
    ("published", 93, "late"), ("model_sha256", "c" * 64, "version"), ("delay", 3, "version"),
    ("features", {"bid": .39, "stale": 0}, "feature"), ("target_probability", .80, "prediction"),
])
def test_shadow_rejects_mismatch_and_lookahead(packets, key, value, error):
    shadow, replay, plan, spec = packets
    shadow["rows"][0][key] = value
    with pytest.raises(ValueError, match=error):
        parity.audit(shadow, replay, plan, spec)
