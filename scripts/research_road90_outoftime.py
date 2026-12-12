"""ROAD TO 90 development: out-of-time replication of the 36-45 cent large-movement classifier.

Train window A = handoff/dev_bundle_20261205 (2026-12-01 00:00Z .. 2026-12-02 03:30Z, 107 markets, manifest-pinned).
Test window B = r3 FIT export (2026-12-08 00:00Z .. 2026-12-09 04:00Z, 112 markets, manifest-pinned).
Threshold is chosen on time-blocked out-of-fold predictions inside window A only, then applied once to B.
B's markets were examined in earlier development, so this is a development replication, not independent validation.
"""
import json, math, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_targets as tg  # noqa: E402
import research_road90_supervised as sup  # noqa: E402

TARGETS = [0.20, 0.25, 0.30, 0.35, 0.40]
HORIZONS = [180, 210, 240, 270, 300]

def main():
    a_path, b_path, outp = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    A = dev.load(a_path); B = dev.load(b_path)
    n_a = len(A)
    res = {"schema": "road90-outoftime.v1", "status": "DEVELOPMENT_REPLICATION_NOT_INDEPENDENT",
           "train_window": {"name": "dev_bundle_20261205", "markets": len(A)},
           "test_window": {"name": "r3_fit_20261208", "markets": len(B)}, "cells": []}
    combined = A + B
    for h in HORIZONS:
        X, meta, ea, xb, mx, tt = tg.build_extended(combined, h)
        mk = meta[:, 0].astype(int)
        for d in TARGETS:
            r = sup.run_cell(X, mk, ea, xb, mx, n_a, "36-45", d, h)
            r["horizon_s"] = h
            res["cells"].append(r)
            print(h, f"+{int(d*100)}", r.get("status"), r.get("oof_auc_train"), r.get("test_auc"),
                  r.get("test_selected_n"), r.get("test_selected_mean_net_end_exit"), flush=True)
    outp.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", outp)

if __name__ == "__main__":
    main()
