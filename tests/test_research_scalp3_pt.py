"""Only synthetic execution evidence; never read the actual reserved cohort."""
from datetime import datetime, timedelta, timezone

import pytest
from tests.test_scalp_notify import ss  # Adds the scripts directory to sys.path.
import research_scalp3_pt as study


def export(count, *, late_bid=False):
    start = datetime(2026, 12, 2, 0, 15, tzinfo=timezone.utc)
    markets = []
    for i in range(count):
        scenarios = {}
        for name, delay in (("registered", 2), ("3", 4), ("5", 6), ("10", 11), ("15", 16)):
            scenarios[name] = [{
                "signal_id": "example", "side": "UP", "entry": .40, "limit": .40,
                "ask_size": 2, "signal_at": 100, "entry_received_at": 100 + delay,
                "notification_delay_s": 1,
                "pt_exit": {"bid": .48, "size": 2, "trigger_at": 130,
                            "received_at": 130 + delay - (1 if late_bid else 0)},
                "s1_exit": {"bid": .45, "size": 2, "trigger_at": 135, "received_at": 135 + delay},
            }]
        markets.append({"ticker": f"KXBTC15M-FIXTURE-{i}", "opens_at": (start + timedelta(minutes=15*i)).isoformat(),
                        "complete": True, "data_defect": False, "fee_multiplier": 1, "scenarios": scenarios})
    return {"arm_installed_at": (start - timedelta(seconds=1)).isoformat(),
            "first_open": start.isoformat(), "markets": markets}


def test_withholds_registered_results_until_300_complete_nondefect_markets():
    short = export(299)
    for market in short["markets"]:
        del market["scenarios"]  # The individual outcomes must remain unread before the gate.
    assert study.evaluate(short)["status"] == "INSUFFICIENT_PROSPECTIVE_MARKETS"
    cohort = export(300)
    cohort["markets"][0]["data_defect"] = True
    assert study.evaluate(cohort)["qualifying_markets"] == 299


def test_paired_metrics_after_costs_and_human_plus_notification_delays():
    report = study.evaluate(export(300))
    section = report["scenarios"]["registered"]
    assert report["status"] == "SUPPORTED"
    assert section["pt_net_per_trade"] == pytest.approx(ss.sc.exit_net(.48, .40, 1))
    assert set(report["scenarios"]) == {"registered", "3", "5", "10", "15"}
    with pytest.raises(ValueError, match="timely executable bid"):
        study.evaluate(export(300, late_bid=True))


def test_missing_exit_evidence_withholds_profitability():
    evidence = export(300)
    evidence["markets"][0]["scenarios"]["registered"][0]["pt_exit"] = None
    assert study.evaluate(evidence)["status"] == "INCOMPLETE_EXECUTION_EVIDENCE"


def test_delay_replay_cannot_remove_a_signal_from_the_frozen_cohort():
    evidence = export(300)
    evidence["markets"][0]["scenarios"]["5"] = []
    with pytest.raises(ValueError, match="same signal cohort"):
        study.evaluate(evidence)


def test_sensitivity_reports_after_fee_signal_risk_and_fill_probability():
    evidence = export(300)
    market = evidence["markets"][0]
    market["predeclared_regime"] = "low-vol"
    market["scenarios"]["5"][0] = {"signal_id": "example", "missed": True}
    report = study.evaluate(evidence)["scenarios"]["5"]
    assert report["fill_probability"] == pytest.approx(299 / 300)
    assert report["pt"]["net_per_signal"] == pytest.approx(report["pt_net_per_trade"] * 299 / 300)
    assert report["pt"]["win_rate"] == 1 and report["pt"]["missed_exit_probability"] == 0
    assert report["predeclared_regimes"]["low-vol"]["markets"] == 1
