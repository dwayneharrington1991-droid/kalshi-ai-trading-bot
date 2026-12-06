"""CAND2: frozen artifacts are hash-pinned, inputs exclude Kalshi prices, CAL1 is a monotone recalibration."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT / "research_artifacts" / "cand2"))
sklearn = pytest.importorskip("sklearn")
import cand2_status as c2  # noqa: E402

needs_fit_version = pytest.mark.skipif(sklearn.__version__ != c2.FIT_SKLEARN,
                                       reason="frozen models are loaded only with the scikit-learn version that fitted them")


def test_artifact_hash_and_feature_list_without_unpickling():
    import hashlib
    assert hashlib.sha256((c2.ART / "cand2_models.pkl").read_bytes()).hexdigest() == c2.SPEC["models_sha256"]
    assert len(c2.BTC) == 11 and len(c2.FLOW) == 10


@needs_fit_version

def test_artifacts_are_hash_pinned_and_btc_only():
    models = c2.load_models()
    feats = c2.BTC + c2.FLOW
    assert not [f for f in feats if any(s in f.lower() for s in ("kalshi", "ask", "bid", "implied", "odds", "yes"))]
    assert models["gbx1"].n_features_in_ == len(feats)


@needs_fit_version
def test_cal1_is_monotone_and_close_to_identity():
    m = c2.load_models()
    ps = [c2.cal1(m, p) for p in (0.3, 0.45, 0.5, 0.55, 0.7)]
    assert ps == sorted(ps) and all(abs(a - b) < 0.05 for a, b in zip(ps, (0.3, 0.45, 0.5, 0.55, 0.7)))


def test_scorer_imports_without_command_line_arguments(monkeypatch):
    import importlib
    monkeypatch.setattr(sys, "argv", ["cand2_status.py"])
    import fit_cand2
    importlib.reload(fit_cand2)                       # must not read sys.argv at import time
    assert fit_cand2.BTC and fit_cand2.FLOW
