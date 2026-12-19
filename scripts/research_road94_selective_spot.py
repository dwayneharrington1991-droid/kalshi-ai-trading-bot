"""Development-only staged opportunity diagnostic on the prior pinned BTC archive."""
from __future__ import annotations

import argparse
from pathlib import Path

from sklearn.ensemble import HistGradientBoostingRegressor
import numpy as np

import research_road94_horizon_precursors as spot
from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file
from research_road94_selective import (FAMILIES, Row, brier_diagnostics, first_warnings, fit, fit_diagnostics, metrics, predict, qualified,
                                       score_diagnostics, threshold_curve)

HORIZONS = (30, 120, 300)
DELAY = 5


def observations(indices, decisions, direction, features, paths, visible, targets):
    hit, unresolved, leads, crossing = spot.first_events(paths, visible, targets)
    output = []
    arrival = spot.PIPELINE_SECONDS + DELAY
    for i in indices:
        entry_known = visible[i, :arrival].all()
        entry = (int(paths[i, arrival - 1] <= 1.) if entry_known else None)
        raw = None if unresolved[i] else int(hit[i])
        timely = int(leads[i] >= arrival + 10) if hit[i] else None if unresolved[i] else 0
        end = int(crossing[i] + DELAY)
        exit_seen = hit[i] and end <= paths.shape[1] and visible[i, crossing[i] - 1:end].all()
        retained = (int(paths[i, end - 1] >= targets[i] and (paths[i, crossing[i] - 1:end] > -5).all())
                    if exit_seen else None)
        adverse = int(np.any(paths[i, :crossing[i]] <= -5.)) if not unresolved[i] else None
        opened = spot.START + int(decisions[i] // 900) * 900
        output.append(Row(str(opened), opened, int(decisions[i]) % 900, "UP" if direction[i] > 0 else "DOWN",
                          tuple(features[i]), float(targets[i]), (entry, raw, timely, retained),
                          adverse, float(end) if exit_seen and retained else None, None,
                          float(leads[i] - arrival) if hit[i] else None))
    return output


def analyze(raw):
    log, volume, buy = raw
    decisions, direction, price, flow = spot.feature_rows(log, volume, buy)
    # Never score the final four-day assessment from 90272 in this study.
    admit = decisions + spot.START + max(HORIZONS) < spot.CAL_END
    decisions, direction, price, flow = (m[admit] for m in (decisions, direction, price, flow))
    absolute = decisions + spot.START
    feature = np.column_stack((price, np.abs(price[:, 0]), flow))
    out = {}
    for h in HORIZONS:
        paths, visible = spot.observed_paths(log, volume, decisions, direction, h)
        complete = visible.all(axis=1)
        target_fit = (absolute + h < spot.TARGET_END) & complete
        peak = np.maximum(0, paths[target_fit].max(axis=1))
        model = HistGradientBoostingRegressor(loss="quantile", quantile=.6, max_iter=30, max_leaf_nodes=6,
                                                early_stopping=False, random_state=90277).fit(price[target_fit], peak)
        targets = np.maximum(5., model.predict(price))
        fit_ids = np.flatnonzero((absolute >= spot.TARGET_END) & (absolute + h < spot.RISK_END))
        check_ids = np.flatnonzero(absolute >= spot.RISK_END)
        train = observations(fit_ids, decisions, direction, feature, paths, visible, targets)
        dev_check = observations(check_ids, decisions, direction, feature, paths, visible, targets)
        report = {"fit_rows": len(train), "development_check_rows": len(dev_check),
                  "development_check_spot_blocks": len({r.market for r in dev_check}),
                  "usable_rows": sum(r.usable == 1 for r in dev_check),
                  "unresolved_rows": sum(r.usable is None for r in dev_check), "models": {}}
        report["fit_conditional_stage_counts"] = [
            {str(k): sum(all(row.labels[:i]) and row.labels[i] == k for row in train) for k in (0, 1, None)}
            for i in range(4)
        ]
        report["stage_label_counts"] = [
            {"positive": sum(row.labels[i] == 1 for row in dev_check),
             "negative": sum(row.labels[i] == 0 for row in dev_check),
             "unknown": sum(row.labels[i] is None for row in dev_check)}
            for i in range(4)
        ]
        out[h] = report
        for family in FAMILIES:
            spec = fit(train, family)
            if spec is None:
                report["models"][family] = {"status": "INSUFFICIENT_STAGE_SUPPORT"}
                continue
            probability = predict(dev_check, family, spec)
            curve = threshold_curve(dev_check, probability, comparisons=len(HORIZONS) * len(FAMILIES))
            report["models"][family] = {
                "development_candidate_cut": qualified(curve), "curve": curve,
                "posthoc_low_cut_diagnostic": [(cut, metrics(dev_check, first_warnings(dev_check, probability, cut)))
                                               for cut in (.01, .025, .05, .10, .20)],
                "risk_and_timing": score_diagnostics(dev_check, family, fit_diagnostics(train, family)),
                "matched_probability_error": brier_diagnostics(dev_check, probability),
            }
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    report = analyze(spot.load(a.archive))
    _new_file(a.out, _json_bytes({"scope": "viewed_development_spot_proxy_no_contract_execution",
                                "archive_sha256": spot.ARCHIVE, "results": report}))


if __name__ == "__main__":
    main()
