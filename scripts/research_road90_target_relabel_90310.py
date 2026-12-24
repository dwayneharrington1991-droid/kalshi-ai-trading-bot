"""Corrected per-horizon target labels (research only, COMMAND 90310 priority 4).

Label version: "horizon-confirm-v3". It is a separate ledger version. Original TARGET_PREDICTION_OUTCOME rows are
never rewritten.

Defect in the producer (scalp_code/scripts/smart_scalp_service.py, tp_exit_step, EXECUTION_VERSION causal-quotes-v2):
one net value per quote is shared by every horizon, and the first target crossing sets one shared arrival time. Every
horizon still pending therefore resolves from the same post-arrival quote, so the 30/60/120/240 s flags are identical
whenever no horizon expires first. Measured on production (read-only, 2026-12-24): 61,664 of 70,624 labelled outcomes
(87.3%) have identical flags across all four horizons; 4,012 of 4,012 labelled outcomes in the last 7 days.

Corrected rule, evaluated independently for each horizon h with deadline D_h = min(fill_t + h, last_exit_s):
  * a crossing is a quote t_c <= D_h with net(quote) >= target;
  * the target is CONFIRMED when a quote t_q with t_c + latency_s <= t_q <= D_h still has net >= target;
  * a stop is net <= -stop at a quote before confirmation; it sets the horizon to False;
  * no confirmation by D_h gives False; no usable quote at all gives None (unscored, not a miss).

The net function is injected. Fees must come from verified evidence; this module does not supply one.
"""
from __future__ import annotations

LABEL_VERSION = "horizon-confirm-v3"


def horizon_confirm_labels(fill_t, quotes, horizons, *, net, target, stop, latency_s, last_exit_s):
    """Return {horizon: True | False | None}.

    quotes: iterable of (t, bid) in time order, observed quotes only.
    net(bid): net exit value of a quote for this position (the caller fixes fill price and fees).
    """
    quotes = [(float(t), bid) for t, bid in quotes if bid is not None and fill_t <= float(t)]
    out = {}
    for h in horizons:
        deadline = min(fill_t + float(h), last_exit_s)
        label = None
        crossed_at = None
        for t, bid in quotes:
            if t > deadline:
                break
            value = net(bid)
            if value is None:
                continue
            if crossed_at is None:
                if value >= target - 1e-9:
                    crossed_at = t
                elif value <= -stop + 1e-9:
                    label = False
                    break
                continue
            if t >= crossed_at + latency_s and value >= target - 1e-9:
                label = True
                break
            if value <= -stop + 1e-9:
                label = False
                break
        if label is None:
            if crossed_at is None and not any(fill_t <= t <= deadline for t, _ in quotes):
                label = None                      # no observed quote inside this horizon: unscored, not a miss
            else:
                label = False
        out[h] = label
    return out


def differs_across_horizons(labels):
    """True when the labels for the scored horizons are not all the same (the producer defect shows as False)."""
    values = {v for v in labels.values() if v is not None}
    return len(values) > 1
