"""Offline per-horizon dynamic-target replay and failure attribution."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter

from research_road90_phase2_master_runner import _num
from research_road94_flip_appreciation import classify_appreciation, economic_target
from research_road94_flip_specialist import LEADS, MANUAL
from research_road94_horizon_kalshi import high_upside

PRICE_EDGES = (.001, .01, .03, .05, .10, .15, .20, .30, .50, .70)
PRICE_BANDS = ("≤0.1%", "0.1–1%", "1–3%", "3–5%", "5–10%", "10–15%", "15–20%", "20–30%",
               "30–50%", "50–70%", "above 70%")
STAGES = ("final_30", "final_60_before_30", "final_120_before_60", "earlier")


def failure(row):
    entry, touch, timely, retained = row.labels
    if entry is None:
        return "entry_unobserved"
    if entry == 0:
        return "entry_repriced"
    if row.adverse == 1:
        return "downside_first"
    if touch is None:
        return "path_unresolved"
    if touch == 0:
        return "target_missed" if row.net is not None else "exit_unresolved"
    if retained is None:
        return "retained_target_unresolved"
    if retained == 0:
        return "target_lost_after_delay"
    if timely != 1:
        return "onset_unobserved" if row.lead is None else "late_warning"
    return "usable_target"


def score_horizons(candidates, targets, slippage):
    """Candidates are PR #46 cases for a single decision with distinct horizons."""
    if not _num(slippage) or not 0 <= slippage <= .05:
        raise ValueError("invalid slippage")
    seen = set()
    decision = None
    results = {}
    for sample, tape, times in candidates:
        key = (sample.market, sample.side, sample.t)
        horizon = sample.horizon
        if decision is None:
            decision = key
        if (key != decision or type(horizon) is not int or horizon in seen or not 0 <= sample.t < sample.t+horizon < 900
                or any(not sample.t < point.observed <= sample.t+horizon for point in sample.future)):
            raise ValueError("mixed decision, duplicate horizon or wrong quote path")
        seen.add(horizon)
        target = targets.get(horizon)
        if not _num(target) or not economic_target(sample.ask, target, sample.fee_multiplier, slippage):
            continue
        rows = {delay: classify_appreciation(sample, tape, times, target, delay, slippage) for delay in MANUAL}
        results[horizon] = {
            "decision": key, "target": target, "deadline": sample.t+horizon,
            "entry_price_band": PRICE_BANDS[bisect_left(PRICE_EDGES, sample.ask)],
            "stage": STAGES[bisect_left((30, 60, 120), 900-sample.t)],
            "seconds_left": 900-sample.t, "cohort": "high_upside" if high_upside(sample.ask, target) else "positive_smaller",
            "delays": {delay: {"status": failure(row), "retained": row.labels[-1], "net": row.net,
                               "usable_lead": row.lead, "time_to_target": row.eta,
                               "usable_at_least": {lead: (bool(row.lead >= lead) if row.labels[-1] == 1
                                                        and row.lead is not None else None)
                                                   for lead in LEADS}} for delay, row in rows.items()},
        }
    if not set(targets) <= seen:
        raise ValueError("target lacks a matching horizon path")
    return results


def paired_failures(champion, challenger, delay):
    """Report paired failure transitions without dropping unresolved decisions."""
    if (delay not in MANUAL or set(champion) != set(challenger)
            or any(champion[key]["decision"] != challenger[key]["decision"] for key in champion)):
        raise ValueError("requires the identical registered comparison keys")
    counts = Counter((champion[key]["delays"][delay]["status"], challenger[key]["delays"][delay]["status"])
                     for key in champion)
    return [{"champion": a, "challenger": b, "count": n} for (a, b), n in sorted(counts.items())]


def observed_lead(*, source, cutoff, inference_start, inference_end, emitted, delivered, executable_entry, onset,
                  reaction):
    """Signed measured lead on one clock. Preserve missing delivery evidence."""
    clocks = (source, cutoff, inference_start, inference_end, emitted, delivered, executable_entry, onset, reaction)
    if (not all(map(_num, clocks)) or reaction not in MANUAL
            or not source <= cutoff <= inference_start <= inference_end <= emitted <= delivered):
        return None
    if executable_entry < delivered + reaction:
        return None
    return {"data_age_at_cutoff_s": cutoff-source, "inference_s": inference_end-inference_start,
            "processing_s": inference_start-cutoff + emitted-inference_end,
            "delivery_s": delivered-emitted, "lead_s": onset-executable_entry}
