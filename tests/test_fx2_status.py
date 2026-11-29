"""FX2: v2 replaces exactly the four v1 withdrawal inputs; any missing or non-finite v2 value excludes the market."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fx2_status as fx2  # noqa: E402


def test_replaces_only_the_four_inputs():
    values = {n: -5000.0 for n in fx2.INPUTS} | {"return_3m": 0.001}
    shadow = {n + "_v2": 0.25 for n in fx2.INPUTS}
    out = fx2.repaired_values(values, shadow)
    assert all(out[n] == 0.25 for n in fx2.INPUTS) and out["return_3m"] == 0.001
    assert values[fx2.INPUTS[0]] == -5000.0                     # frozen record untouched
    assert len(fx2.INPUTS) == 4 and all("liquidity_withdrawal_fraction" in n for n in fx2.INPUTS)


def test_missing_or_nonfinite_v2_excludes_the_market():
    values = {n: 0.1 for n in fx2.INPUTS}
    good = {n + "_v2": 0.1 for n in fx2.INPUTS}
    assert fx2.repaired_values(values, None) is None
    for bad in (None, float("nan"), float("inf"), "0.1"):
        assert fx2.repaired_values(values, good | {fx2.INPUTS[2] + "_v2": bad}) is None
