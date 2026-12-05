"""Feature-parity monitor: independent return reconstruction, drift/clip/missing flags."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import feature_parity_8768 as fp  # noqa: E402

OPEN = "2026-11-29T05:00:00+00:00"
O = 1795928400


def test_reconstruction_uses_only_bars_closed_by_the_opening():
    candles = [{"start": str(O - 60 * i), "close": str(100 + i)} for i in range(70, 0, -1)]
    candles.append({"start": str(O), "close": "999"})                    # the bar after the open is ignored
    r = fp.reconstruct_returns(candles, OPEN)
    assert r["return_1m"] == math.log(101 / 102)                          # last closed bar starts at O-60
    assert r["return_60m"] == math.log(101 / 161)


def test_flags_catch_shift_spread_clip_and_missing():
    prep = {"names": ["good", "broken", "gappy"], "means": [0.0, 0.0, 0.0], "scales": [1.0, 0.4, 1.0]}
    vals = {"good": [1.0, -1.0, 1.2, -1.2] * 3, "broken": [-500.0, 0.0, -3.0, 0.1] * 3,
            "gappy": [None] * 9 + [1.0, 1.1, 0.9]}
    names = {f["feature"]: f["reasons"] for f in fp.flags(fp.distribution(vals, prep))}
    assert "good" not in names
    assert any("pinned at clip" in r for r in names["broken"]) and any("spread" in r for r in names["broken"])
    assert names["gappy"] == ["missing 75%"]                         # 3 present values: no spread verdict
