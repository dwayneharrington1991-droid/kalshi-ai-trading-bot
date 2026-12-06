import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sledgehammer_results_report as rr  # noqa: E402


def _econ(frac_ci, net_ci, point=0.6):
    return {"eligible": 200, "selected": 50, "markets": 20, "coverage": 0.25, "verified_hits": 20,
            "verified_target_labels": 45, "profitable_fraction_bounds": [point, point + 0.1],
            "profit_fraction_lower_bound_ci95": frac_ci, "lower_net_per_call": 0.01, "lower_net_ci95": net_ci,
            "lower_net_per_eligible": 0.0025, "average_win": 0.05, "average_loss": -0.08,
            "max_drawdown_lower_path": 0.4, "median_seconds_given_hit": 61.0, "pnl_unresolved": 3}


def _summary(econ):
    return {"registry_sha256": "r3", "generated_at": "2026-12-11T14:20:00Z",
            "jobs": {"eval-exit-confirmation": {"status": "DONE"}, "eval-bid-d3": {"status": "FAILED_FINAL"}},
            "results": {"exit-confirmation": {"delays": {"5": {"baseline": econ, "midpoint_confirmed": econ,
                                                               "paired_verified_delta95": [-0.01, 0.02]}}}}}


def test_report_never_claims_85_without_registered_bounds():
    text, verdict, done, total = rr.render(_summary(_econ([0.5, 0.7], [-0.02, 0.03])))
    assert verdict == "NOT established" and "85% is NOT established" in text and (done, total) == (1, 2)
    assert "Directional (UP/DOWN settlement) accuracy: not part of r3" in text
    assert "-8.00c" in text and "FAILED_FINAL" in text


def test_report_states_rule_met_only_when_both_lower_bounds_pass():
    _, verdict, _, _ = rr.render(_summary(_econ([0.86, 0.95], [0.001, 0.03], point=0.9)))
    assert verdict.startswith("ESTABLISHED")
    _, verdict, _, _ = rr.render(_summary(_econ([0.86, 0.95], [-0.001, 0.03], point=0.9)))
    assert verdict == "NOT established"


def test_report_handles_missing_results():
    text, verdict, done, total = rr.render({"jobs": {}, "results": {}})
    assert verdict == "NOT established" and (done, total) == (0, 0) and "no validated result" in text
