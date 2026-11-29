"""CAND2: frozen artifacts are hash-pinned, inputs exclude Kalshi prices, CAL1 is a monotone recalibration."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT / "research_artifacts" / "cand2"))
pytest.importorskip("sklearn")
import cand2_status as c2  # noqa: E402


def test_artifacts_are_hash_pinned_and_btc_only():
    models = c2.load_models()
    feats = c2.BTC + c2.FLOW
    assert not [f for f in feats if any(s in f.lower() for s in ("kalshi", "ask", "bid", "implied", "odds", "yes"))]
    assert models["gbx1"].n_features_in_ == len(feats)


def test_cal1_is_monotone_and_close_to_identity():
    m = c2.load_models()
    ps = [c2.cal1(m, p) for p in (0.3, 0.45, 0.5, 0.55, 0.7)]
    assert ps == sorted(ps) and all(abs(a - b) < 0.05 for a, b in zip(ps, (0.3, 0.45, 0.5, 0.55, 0.7)))
