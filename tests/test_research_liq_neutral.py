"""LIQ-NEUTRAL replay: only the four defective inputs change; scoring uses the exact 0.55/0.45 boundaries."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_liq_neutral as rl  # noqa: E402


def test_neutralize_replaces_only_the_four_defective_inputs_with_training_means():
    means = {k: 0.01 * i for i, k in enumerate(rl.DEFECTIVE)} | {"return_1m": 0.5}
    f = {k: -1e6 for k in rl.DEFECTIVE} | {"return_1m": 0.002, "other": None}
    g = rl.neutralize(f, means)
    assert all(g[k] == means[k] for k in rl.DEFECTIVE)
    assert g["return_1m"] == 0.002 and g["other"] is None and f[rl.DEFECTIVE[0]] == -1e6


def test_neutralized_inputs_have_zero_standardized_value_and_no_missing_flag():
    from src.signals_display import learning
    prep = {"names": list(rl.DEFECTIVE), "means": [0.1, 0.2, 0.3, 0.4], "scales": [1.0] * 4}
    x = learning.transform(rl.neutralize({k: -999.0 for k in rl.DEFECTIVE}, rl.training_means(
        {"components": [{"preprocessor": prep}]})), prep)
    assert x == [0.0] * 4 + [0] * 4 + [1.0]
    clipped = learning.transform({k: -999.0 for k in rl.DEFECTIVE}, prep)
    assert clipped[:4] == [-8] * 4                     # the live defect: every value saturates at the clip


def test_metrics_use_exact_threshold_boundaries():
    rows = [("a", "t", 1, 0.55, 0.5), ("b", "t", 0, 0.45, 0.5), ("c", "t", 1, 0.5, 0.5), ("d", "t", 1, 0.45, 0.5)]
    m = rl.metrics(rows, 3)
    assert m["calls"] == 3 and m["right"] == 2 and m["coverage"] == pytest.approx(0.75)
    assert rl.metrics(rows, 4)["calls"] == 0 and rl.metrics(rows, 4)["accuracy"] is None


def test_paired_ci_sign_favours_the_better_column():
    rows = [("x", "t", y, 0.6 if y else 0.4, 0.7 if y else 0.3) for y in (0, 1) * 50]
    mean, lo, hi = rl.paired_ci(rows, 3, 4, reps=200)
    assert mean < 0 and hi < 0
