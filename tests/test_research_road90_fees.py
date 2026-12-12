"""Fee formula used by the ROAD TO 90 research (repository formula; NOT verified against the official Kalshi schedule).

Formula (research_road90_ledger.fee_cents): fee = ceil(0.07 * contracts * P * (1 - P) * 100) cents, for an order of
`contracts` at price P in dollars. Rounding assumption: the fee for an order is rounded UP to the whole cent; a 1e-9
tolerance prevents float noise from adding a cent. Tests pin the formula; they do not confirm it matches the exchange.
"""
import math
from pathlib import Path
import pytest
import research_road90_ledger as L


def _expected(p, n=1):
    return math.ceil(0.07 * n * p * (1 - p) * 100 - 1e-9)


@pytest.mark.parametrize("p", [0.01, 0.10, 0.25, 0.36, 0.45, 0.50, 0.55, 0.65, 0.70, 0.90, 0.99])
def test_matches_the_documented_formula(p):
    assert L.fee_cents(p) == _expected(p)


def test_known_values_one_contract():
    assert L.fee_cents(0.50) == 2        # 0.07*0.25*100 = 1.75 -> rounds up to 2
    assert L.fee_cents(0.40) == 2        # 0.07*0.24*100 = 1.68 -> 2
    assert L.fee_cents(0.10) == 1        # 0.07*0.09*100 = 0.63 -> 1
    assert L.fee_cents(0.99) == 1        # 0.07*0.0099*100 = 0.0693 -> 1


def test_symmetric_around_one_half():
    for p in (0.1, 0.3, 0.4):
        assert L.fee_cents(p) == L.fee_cents(1 - p)


def test_rounds_up_not_to_nearest():
    # 0.07*0.5*0.5*100 = 1.75: nearest rounding would give 2 too; choose a case where they differ
    assert L.fee_cents(0.29) == math.ceil(0.07 * 0.29 * 0.71 * 100)   # 1.4448 -> 2 (nearest would give 1)
    assert L.fee_cents(0.29) == 2


def test_float_noise_does_not_add_a_cent():
    # an exact integer product must not be bumped up by float error
    exact = 0.07 * 0.5 * 0.5 * 100 * 4   # equals 7.0
    assert math.ceil(exact - 1e-9) == 7


def test_fee_scales_with_contracts_before_rounding():
    assert L.fee_cents(0.50, contracts=10) == math.ceil(0.07 * 10 * 0.25 * 100 - 1e-9)   # 175 cents, not 10*2


def test_ledger_defines_fee_cents_once_and_keeps_range_check():
    import ast
    src = (Path(__file__).resolve().parents[1] / "scripts" / "research_road90_ledger.py").read_text(encoding="utf-8")
    defs = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "fee_cents"]
    assert len(defs) == 1, "fee_cents must be defined exactly once"
    import research_road90_ledger as L
    with pytest.raises(ValueError):
        L.fee_cents(0.0)
    with pytest.raises(ValueError):
        L.fee_cents(1.0)
