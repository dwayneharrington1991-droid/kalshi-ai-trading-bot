"""Engine F derivatives features in research_xex: point-in-time, signed toward the contract, None without data."""
import csv
import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
np = pytest.importorskip("numpy")
rx = pytest.importorskip("research_xex")


def _gz(path, rows, cols):
    with gzip.open(path, "wt", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def test_deriv_features_point_in_time_and_signed(tmp_path):
    rx.DERIV = None
    assert all(v is None for v in rx.deriv_features(1000.0, 1, {}).values())
    snaps = []
    for t in range(0, 1000, 10):
        oi = 100 + (t / 10.0 if t <= 700 else 1e6)             # a huge jump AFTER T=700 must not leak
        snaps.append({"ts": t, "venue": "kraken", "mark": 60006 + t / 100, "index_px": 60000, "funding": 1e-5,
                      "open_interest": oi})
    _gz(tmp_path / "s.csv.gz", snaps, ["ts", "venue", "mark", "index_px", "funding", "open_interest"])
    _gz(tmp_path / "l.csv.gz", [{"venue": "okx", "ts": 650, "side": "buy", "pos_side": "short", "size": 3},
                                {"venue": "okx", "ts": 690, "side": "sell", "pos_side": "long", "size": 1},
                                {"venue": "okx", "ts": 900, "side": "sell", "pos_side": "long", "size": 99}],
        ["venue", "ts", "side", "pos_side", "size"])
    rx.load_deriv([tmp_path / "s.csv.gz"], [tmp_path / "l.csv.gz"])
    mid = rx.Series()
    mid.t, mid.v = [400.0, 700.0], [60000.0, 60100.0]
    up = rx.deriv_features(700.0, 1, {("coinbase", "mid"): mid})
    dn = rx.deriv_features(700.0, -1, {("coinbase", "mid"): mid})
    assert up["f_basis"] > 0 and dn["f_basis"] == -up["f_basis"]
    assert abs(up["f_liq_imb300"] - 0.5) < 1e-9                 # (3 - 1) / 4, the later 99 excluded
    assert 0 < up["f_oi_x_mom300"] < 1e4                        # no leak of the post-T jump
    assert up["f_funding"] == pytest.approx(0.1)
    rx.DERIV = None
