"""FX1: neutralising named inputs uses training means; scoring is paired and reproduction-checked."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT))
import fx1_status as fx  # noqa: E402


def test_neutralisation_sets_only_the_named_inputs_to_training_means():
    prep = {"names": ["return_1m", fx.INPUTS[0], fx.INPUTS[3]], "means": [0.1, -0.04, -0.006], "scales": [1, 1, 1]}
    v = fx.neutral_values({"return_1m": 0.5, fx.INPUTS[0]: -230376.0, fx.INPUTS[3]: -5.0}, prep)
    assert v == {"return_1m": 0.5, fx.INPUTS[0]: -0.04, fx.INPUTS[3]: -0.006}


def test_metrics_and_paired_interval():
    m = fx.metrics([0.6, 0.4, 0.52], [1, 1, 0])
    assert m["calls"] == 2 and m["right"] == 1 and m["up_calls"] == 1 and m["down_calls"] == 1
    ci = fx.paired_ci([0.6] * 50, [0.7] * 50, [1] * 50)
    assert ci[0] < 0 and ci[1] < 0                                  # better probabilities give a negative CI


def test_start_is_in_ledger_format():
    assert fx.START.endswith("+00:00")
