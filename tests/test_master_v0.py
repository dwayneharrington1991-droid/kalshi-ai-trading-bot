"""MASTER v0 shadow inference: pinned artifact, separate heads, no imputation, live features == training features."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import research_master_v0 as rm  # noqa: E402
import scalp_master as m  # noqa: E402

ART = ROOT / "research_artifacts/master/master_v0.json"


def side(ask=0.45, bid=0.44, scores=None):
    sc = scores or {"tox": 0.55, "chart2": 0.48, "mom": 0.62, "flow": 0.7}
    return {"bid": bid, "ask": ask, "mom_cents": 6.0, "flow60": 0.4, "scores": sc, "agreement": m.agreement(sc)}


def test_pinned_artifact_loads_and_tampering_disables_it(tmp_path):
    model = m.load_master_v0(ART)
    assert model and set(model["heads"]) == {"settle", "hit5"} and "not validated" in model["label"]
    assert m.load_master_v0() == model
    bad = tmp_path / "x.json"
    bad.write_bytes(ART.read_bytes() + b" ")
    assert m.load_master_v0(bad) is None


def test_missing_engine_is_never_imputed():
    model = m.load_master_v0(ART)
    assert m.master_v0_score(model, side(scores={"tox": 0.5, "chart2": None, "mom": 0.5, "flow": 0.5}), 400) is None
    assert m.master_v0_score(None, side(), 400) is None


def test_live_score_uses_exactly_the_training_features():
    model = m.load_master_v0(ART)
    s = side()
    row0 = {"ts": rm.U(2026, 12, 5, 1), "ticker": "T", "secs_left": 400.0, "quote_fresh": True,
            "sides": {"UP": s, "DOWN": side(ask=0.56, bid=0.55)}}
    row1 = dict(row0, ts=row0["ts"] + 30, secs_left=370.0)
    x = next(d["x"] for d in rm.build([row0, row1], {"T": "UP"}) if d["side"] == "UP")
    got = m.master_v0_score(model, s, 400.0)
    for head, h in model["heads"].items():
        z = h["intercept"] + sum(c * x[rm.NAMES.index(n)] for c, n in zip(h["coef"], h["cols"]))
        p = 1 / (1 + math.exp(-(h["cal"][0] * z + h["cal"][1])))
        assert abs(got[head] - p) < 1e-4


def test_artifact_resolves_in_oracle_layout_and_repo_layout(tmp_path):
    import importlib.util, shutil
    scripts = tmp_path / "scalp_code" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(m.__file__, scripts / "scalp_master.py")
    shutil.copy(ART, scripts / "master_v0.json")        # installer staging (no research_artifacts on Oracle)
    spec = importlib.util.spec_from_file_location("sm_oracle", scripts / "scalp_master.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.MASTER_V0_PATH == scripts / "master_v0.json" and mod.load_master_v0() is not None
