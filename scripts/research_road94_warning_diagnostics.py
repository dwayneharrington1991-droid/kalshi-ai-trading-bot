"""Reproduce the frozen 90272 120-second warning and attribute its failures."""
from __future__ import annotations

import argparse
from pathlib import Path
from unittest.mock import patch

import numpy as np

import research_road94_horizon_precursors as prior
from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file


def diagnose(archive):
    original_features, horizons = prior.feature_rows, prior.HORIZONS
    original_score = prior.score_policy
    details = {}

    def features(*args):
        with patch.object(prior, "HORIZONS", horizons):
            return original_features(*args)

    def scoring(probability, decisions, truth, unknown, lead, crossing, threshold):
        report = original_score(probability, decisions, truth, unknown, lead, crossing, threshold)
        if threshold != .5 or details:
            return report
        # Keep precisely the first price-only warning per chronological block.
        flagged = np.flatnonzero(probability >= threshold)
        _, first = np.unique(decisions[flagged] // 900, return_index=True)
        chosen = flagged[first]
        reached = truth[chosen]
        missing = unknown[chosen]
        required = prior.PIPELINE_SECONDS + 5 + 10
        details.update({
            "warnings": len(chosen),
            "mean_predicted_target_hit_probability": float(probability[chosen].mean()),
            "observed_target_hits_before_lead_filter": int(reached.sum()),
            "observed_target_hits_but_late": int((reached & (lead[chosen] < required)).sum()),
            "observed_actionable_hits": int((reached & (lead[chosen] >= required)).sum()),
            "unresolved": int(missing.sum()),
            "observed_no_hit": int((~reached & ~missing).sum()),
            "unresolved_share_all_candidate_rows": float(unknown.mean()),
            "score": report,
        })
        return report

    with (patch.object(prior, "HORIZONS", (120,)), patch.object(prior, "feature_rows", features),
          patch.object(prior, "score_policy", scoring)):
        price = prior.experiment(*prior.load(archive))[120]["models"]["price"]
    if details["warnings"] != 179 or details["observed_actionable_hits"] != 1 or details["unresolved"] != 148:
        raise ValueError("reproduction does not match the published benchmark")
    return {"scope": "diagnostics_of_viewed_90272_assessment_only", "brier_resolved": price["resolved_brier"],
            "fit_prevalence_brier": price["fit_prevalence_brier"], "warning_diagnostics": details}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    _new_file(args.out, _json_bytes(diagnose(args.archive)))


if __name__ == "__main__":
    main()
