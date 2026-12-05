"""IND1: frozen BTC-only model, no Kalshi input, missing features excluded, prospective start format."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ind1_status as ind  # noqa: E402


def test_frozen_model_uses_only_btc_features_and_rejects_missing_inputs():
    assert not any("kalshi" in f.lower() or "quote" in f.lower() for f in ind.MODEL["features"])
    base = {f: m for f, m in zip(ind.MODEL["features"], ind.MODEL["mean"])}
    p = ind.predict(base)
    assert abs(p - 1 / (1 + 2.718281828459045 ** -ind.MODEL["intercept"])) < 1e-9     # at the means: intercept only
    assert ind.predict({**base, ind.MODEL["features"][0]: None}) is None


def test_model_id_and_start_format():
    import hashlib, json
    art = {k: v for k, v in ind.MODEL.items() if k != "model_id"}
    assert hashlib.sha256(json.dumps(art, sort_keys=True).encode()).hexdigest()[:16] == ind.MODEL["model_id"]
    assert ind.START.endswith("+00:00") and ind.SPEC["model_id"] == ind.MODEL["model_id"]
