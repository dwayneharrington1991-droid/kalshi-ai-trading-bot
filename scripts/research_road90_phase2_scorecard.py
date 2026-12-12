"""Offline scorecard for ROAD TO 90 research ledger v2.

The caller supplies independently observed binary outcomes and hypothetical
execution records from a registered, eligible cohort. Forecasted return, prices
and probabilities cannot manufacture an outcome. This module does not mutate
the ledger or send alerts.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from math import isfinite, log
from pathlib import Path
import json
import re
from statistics import mean, median


DIGEST = re.compile(r"[0-9a-f]{64}")
SIDES = {"yes": "UP", "no": "DOWN", "UP": "UP", "DOWN": "DOWN"}
CALLS = {"positive", "negative", "abstain"}
STATUSES = {"hit", "missed", "not_filled", "expired", "unresolved"}
RESOLVED = {"hit": 1, "missed": 0}
REACTIONS = (3, 5, 10, 15)
NEW_SCOPE_START = datetime(2026, 12, 17, 18, tzinfo=timezone.utc).timestamp()
MAX_LEDGER_BYTES = 32 * 1024 * 1024
PRICE_BANDS = (
    (.001, "through_0.1c"), (.005, "above_0.1c_through_0.5c"),
    (.10, "1_to_10c"),
    (.29, "above_10c_through_29c"), (.35, "above_29c_through_35c"),
    (.45, "above_35c_through_45c"), (.55, "above_45c_through_55c"),
    (.65, "above_55c_through_65c"), (.70, "above_65c_through_70c"),
)


def _number(value, name, *, minimum=None, maximum=None):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        raise ValueError(f"{name} is outside its allowed range")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError(f"{name} must be a nonempty string of up to 160 characters")
    return value


def _digest(value, name):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError(f"{name} must be a lowercase SHA-256 digest")
    return value


def _verified(record):
    if not isinstance(record, dict):
        raise ValueError("ledger record must be an object")
    fingerprint = _digest(record.get("sha256"), "record digest")
    body = {key: value for key, value in record.items() if key != "sha256"}
    # This is the canonical encoding of the newer ledger v2 writer.
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if sha256(encoded).hexdigest() != fingerprint:
        raise ValueError("ledger record digest mismatch")
    return fingerprint, body


def _prediction(record, as_of):
    model = _text(record.get("model_id"), "model_id")
    market = _text(record.get("market"), "market")
    if record.get("side") not in tuple(SIDES) or record.get("call") not in tuple(CALLS):
        raise ValueError("invalid prediction side or call")
    side = SIDES[record["side"]]
    decision = _number(record.get("decision_t"), "decision_t", minimum=0, maximum=as_of)
    horizon = record.get("horizon_s")
    if type(horizon) is not int or not 1 <= horizon <= 900:
        raise ValueError("horizon_s must be a positive integral time in this market")
    deadline = decision + horizon
    _number(record.get("emitted_at"), "emitted_at", minimum=decision, maximum=min(as_of, deadline))
    if "market_close_t" in record:
        _number(record["market_close_t"], "market_close_t", minimum=deadline, maximum=decision + 900)
    if "market_open_t" in record:
        opened = _number(record["market_open_t"], "market_open_t", minimum=0, maximum=decision)
        if record.get("market_close_t") != opened + 900:
            raise ValueError("market open and close must span exactly 900 seconds")
    if record.get("probability") is not None:
        if record["call"] == "abstain":
            raise ValueError("abstention carries a probability")
        _number(record["probability"], "probability", minimum=0, maximum=1)
    price = record.get("entry_ask")
    if price is not None:
        _number(price, "entry_ask", minimum=.001, maximum=.999)
    target = record.get("target")
    if isinstance(target, str):
        _text(target, "target")
    else:
        _number(target, "target")
    protocol = _digest(record.get("protocol_sha256"), "protocol_sha256")
    artifact = _digest(record.get("model_digest"), "model_digest")
    outcome_id = _text(record.get("outcome_id"), "outcome_id")
    family = record.get("family", "scalp")
    if family not in {"scalp", "sell", "flip", "other"}:
        raise ValueError("unsupported signal family")
    if type(record.get("baseline", False)) is not bool:
        raise ValueError("baseline must be boolean")
    regime = _text("unclassified" if record.get("regime") is None else record["regime"], "regime")
    if price is None:
        band = "unknown"
    elif .005 < price < .01:
        band = "above_0.5c_below_1c"
    else:
        band = next((name for high, name in PRICE_BANDS if price <= high), "above_70c")
    cell = (protocol, outcome_id, family, side, horizon, target)
    identity = (model, artifact)
    key = (market, decision)
    return {**record, "cell": cell, "identity": identity, "key": key, "price_band": band, "regime": regime,
            "family": family}


def _replay_net(execution, record, observed, status):
    if not isinstance(execution, dict) or execution.get("kind") != "hypothetical_replay":
        raise ValueError("execution economics require explicit hypothetical replay")
    if record["call"] != "positive" or record["family"] == "flip":
        raise ValueError("execution economics require a positive tradable call")
    quantity = _number(execution.get("qty"), "executed quantity", minimum=0)
    fees = _number(execution.get("fees_cents"), "execution fees", minimum=0)
    if quantity == 0:
        if status != "not_filled" or fees != 0 or execution.get("entry_price") is not None or execution.get("exit_price") is not None:
            raise ValueError("unfilled replay cannot report prices, fees or an outcome other than not_filled")
        return 0.
    if status not in RESOLVED:
        raise ValueError("a filled replay must have a completed observation")
    entry_at = _number(execution.get("entry_at"), "entry_at", minimum=record["emitted_at"], maximum=observed)
    _number(execution.get("exit_at"), "exit_at", minimum=entry_at,
            maximum=min(observed, record.get("market_close_t", observed)))
    entry = _number(execution.get("entry_price"), "entry_price", minimum=.001, maximum=.999)
    exit_price = _number(execution.get("exit_price"), "exit_price", minimum=.001, maximum=.999)
    if record["family"] == "scalp" and entry > .70:
        raise ValueError("hypothetical scalp entry exceeds the approved maximum")
    size, pay, receive, cost = (Decimal(str(x)) for x in (quantity, entry, exit_price, fees))
    return _number(float(size * (receive - pay) * 100 - cost), "replay net")


def _outcome(record, prediction, as_of):
    status = record.get("status")
    if status not in STATUSES:
        raise ValueError("unknown outcome status")
    decision = prediction["decision_t"]
    deadline = decision + prediction["horizon_s"]
    observed = _number(record.get("observed_through"), "observed_through",
                       minimum=prediction["emitted_at"], maximum=as_of)
    if status in {*RESOLVED, "not_filled"}:
        if observed < deadline:
            raise ValueError("completed outcome predates the target horizon")
        _digest(record.get("evidence_sha256"), "outcome evidence_sha256")
    if prediction["family"] == "flip":
        stage = prediction.get("warning_stage", "anticipated")
        if stage not in {"anticipated", "developing"}:
            raise ValueError("unsupported warning stage")
        onset = record.get("onset_at")
        if status == "hit" and onset is None:
            raise ValueError("positive reversal requires observed onset evidence")
        if onset is not None:
            _number(onset, "onset_at", minimum=max(0, decision - 900), maximum=min(deadline, observed))
            if (status == "hit" and onset <= decision) or (status != "hit" and onset > decision):
                raise ValueError("reversal onset contradicts the target window")
        if "delivered_at" in record:
            _number(record["delivered_at"], "delivered_at", minimum=prediction["emitted_at"], maximum=observed)
    elif "onset_at" in record or "delivered_at" in record:
        raise ValueError("reversal evidence attached to non-FLIP outcome")
    return {**record, "truth": RESOLVED.get(status),
            "net_cents": (_replay_net(record["execution"], prediction, observed, status)
                          if "execution" in record else None)}


def scanner_prediction_fields(scan, *, regime=None, baseline=False):
    """Map the structured scanner dictionary to ledger.record_prediction fields."""
    quote = scan.get("quote") or {}
    entry_ask = quote.get("ask", scan.get("entry_ask"))
    return {
        "market": scan["market_ticker"], "side": scan["side"], "decision_t": scan["decision_t"],
        "emitted_at": scan["emitted_at"], "market_open_t": scan["close_t"] - 900,
        "market_close_t": scan["close_t"], "horizon_s": scan["horizon_s"],
        "target": scan["target"], "outcome_id": scan["outcome_id"], "model_id": scan["model_id"],
        "model_digest": scan["model_digest"], "protocol_sha256": scan["protocol_sha256"],
        "call": scan["call"], "probability": scan.get("probability"), "entry_ask": entry_ask,
        "family": scan.get("family", "scalp"), "regime": regime, "baseline": baseline,
    }


def _calibration(rows):
    by_bin = defaultdict(list)
    losses = []
    for prediction, outcome in rows:
        p = prediction.get("probability")
        if p is None or outcome["truth"] is None:
            continue
        y = outcome["truth"]
        by_bin[min(9, int(p * 10))].append((p, y))
        clipped = min(1 - 1e-12, max(1e-12, p))
        losses.append(((p - y) ** 2, -log(clipped if y else 1 - clipped)))
    brier, log_loss = zip(*losses) if losses else ([], [])
    bins = [{"lower_probability": band / 10, "n": len(pairs),
             "mean_probability": mean(p for p, _ in pairs), "observed_rate": mean(y for _, y in pairs)}
            for band, pairs in sorted(by_bin.items())]
    return {"n": len(losses), "brier": mean(brier) if brier else None,
            "log_loss": mean(log_loss) if log_loss else None, "bins": bins}


def _flip(rows):
    seen_events, alerted = set(), set()
    delivered = defaultdict(float)
    false_alarms = late = duplicate = developing = unresolved_warnings = good_warnings = 0
    model_lead = []
    for p, o in sorted(rows, key=lambda row: row[0]["emitted_at"]):
        onset = o.get("onset_at")
        event = (p["market"], onset) if onset is not None else None
        if event is not None and o["truth"] == 1:
            seen_events.add(event)
        if p["call"] != "positive":
            continue
        if p.get("warning_stage", "anticipated") == "developing":
            developing += 1
        elif o["truth"] is None:
            unresolved_warnings += 1
        elif onset is None:
            false_alarms += 1
        elif onset <= p["emitted_at"]:
            late += 1
        else:
            if event in alerted:
                duplicate += 1
            else:
                alerted.add(event)
                good_warnings += 1
                model_lead.append(onset - p["emitted_at"])
            if o.get("delivered_at") is not None:
                delivered[event] = max(delivered.get(event, float("-inf")), onset - o["delivered_at"])
    observed_delivery_lead = list(delivered.values())
    return {"observed_events": len(seen_events), "events_warned_before_onset": len(alerted),
            "missed_events": len(seen_events - alerted), "distinct_advance_warnings": good_warnings,
            "repeated_event_warnings": duplicate, "false_alarms": false_alarms, "late_warnings": late,
            "developing_only_warnings": developing, "unresolved_warnings": unresolved_warnings,
            "model_lead_s_median": median(model_lead) if model_lead else None,
            "events_with_delivery_evidence": len(delivered),
            "delivered_lead_s_median": median(observed_delivery_lead) if delivered else None,
            "usable_event_counts_by_reaction_s": {str(delay): sum(lead > delay for lead in delivered.values())
                                                  for delay in REACTIONS}}


def _summarize(rows):
    statuses = Counter(o["status"] for _, o in rows)
    resolved = [(p, o) for p, o in rows if o["truth"] is not None]
    calls = [(p, o) for p, o in resolved if p["call"] != "abstain"]
    correct = sum((p["call"] == "positive") == o["truth"] for p, o in calls)
    nets = [o["net_cents"] for _, o in rows if o["net_cents"] is not None]
    wins = [value for value in nets if value > 0]
    losses = [value for value in nets if value < 0]
    positive_calls = sum(p["call"] == "positive" for p, _ in rows)
    resolved_positive_calls = sum(p["call"] == "positive" for p, _ in calls)
    target_hits = sum(p["call"] == "positive" and o["truth"] == 1 for p, o in calls)
    return {"opportunities": len(rows), "settled": len(resolved),
            "called": sum(p["call"] != "abstain" for p, _ in rows),
            "abstained": sum(p["call"] == "abstain" for p, _ in rows),
            "coverage": sum(p["call"] != "abstain" for p, _ in rows) / len(rows),
            "outcomes": {status: statuses[status] for status in sorted(STATUSES)},
            "scored_calls": len(calls), "correct": correct, "incorrect": len(calls) - correct,
            "accuracy": correct / len(calls) if calls else None,
            "positive_calls": positive_calls, "resolved_positive_calls": resolved_positive_calls,
            "target_hits": target_hits, "target_hit_rate": target_hits / resolved_positive_calls if resolved_positive_calls else None,
            "calibration": _calibration(rows),
            "hypothetical_after_fees": {
                "observed_replays": len(nets), "positive_calls_missing_execution": positive_calls - len(nets),
                "wins": len(wins), "losses": len(losses), "flat_or_unfilled": len(nets) - len(wins) - len(losses),
                "sum_net_cents": sum(nets) if nets else None,
                "expectancy_observed_replay_net_cents": mean(nets) if nets else None,
                "average_win_cents": mean(wins) if wins else None,
                "average_loss_cents": mean(losses) if losses else None,
            }}


def _paired(candidate, baseline):
    overlapping = sorted(set(candidate) & set(baseline))
    shared = [key for key in overlapping
              if candidate[key][0].get("entry_ask") == baseline[key][0].get("entry_ask")]
    counts = Counter()
    brier, net, accuracy = [], [], []
    for key in shared:
        cp, co = candidate[key]
        bp, bo = baseline[key]
        if co["truth"] is None or bo["truth"] is None:
            counts["pending_or_unresolved"] += 1
        elif co["truth"] != bo["truth"]:
            raise ValueError("different settled labels on the same matched opportunity")
        elif co.get("onset_at") != bo.get("onset_at"):
            raise ValueError("different reversal onset on the same matched opportunity")
        else:
            outcome = co["truth"]
            if "probability" in cp and "probability" in bp and cp["probability"] is not None and bp["probability"] is not None:
                brier.append((bp["probability"] - outcome) ** 2 - (cp["probability"] - outcome) ** 2)
            if cp["call"] != "abstain" and bp["call"] != "abstain":
                accuracy.append(int((cp["call"] == "positive") == outcome) - int((bp["call"] == "positive") == outcome))
        if co["net_cents"] is not None and bo["net_cents"] is not None:
            net.append(co["net_cents"] - bo["net_cents"])
    return {"matched_opportunities": len(shared), "excluded_different_entry_quote": len(overlapping) - len(shared),
            "unresolved_pairs": counts["pending_or_unresolved"],
            "direction_pairs": len(accuracy), "accuracy_delta": mean(accuracy) if accuracy else None,
            "probability_pairs": len(brier), "brier_reduction": mean(brier) if brier else None,
            "execution_pairs": len(net), "observed_net_cents_delta": mean(net) if net else None}


def score_records(records: Iterable[dict], *, as_of: float, window=None, protocol_sha256=None):
    """Validate an immutable scoped v2 ledger and report metrics with explicit denominators."""
    _number(as_of, "as_of", minimum=0)
    if protocol_sha256 is not None:
        _digest(protocol_sha256, "protocol_sha256")
    pending, outcomes, fingerprints = {}, {}, set()
    models = defaultdict(dict)
    baseline_ids = {}
    for raw in records:
        fingerprint, record = _verified(raw)
        if fingerprint in fingerprints:
            raise ValueError("duplicate immutable record")
        fingerprints.add(fingerprint)
        if record.get("kind") == "prediction":
            p = _prediction(record, as_of)
            if window is not None:
                op, cl = p.get("market_open_t"), p.get("market_close_t")
                if op is None or cl is None or not window[0] <= op <= p["decision_t"] < cl <= window[1]:
                    raise ValueError("whole market must be inside the approved evaluation scope")
            if protocol_sha256 is not None and p["protocol_sha256"] != protocol_sha256:
                raise ValueError("prediction outside the approved protocol")
            pending[fingerprint] = p
        elif record.get("kind") == "outcome":
            parent = _digest(record.get("prediction_sha256"), "prediction_sha256")
            if parent not in pending or parent in outcomes:
                raise ValueError("outcome must reference one prior prediction")
            outcomes[parent] = _outcome(record, pending[parent], as_of)
        else:
            raise ValueError("unsupported v2 ledger record")
    for fingerprint, p in pending.items():
        cell, identity, key = p["cell"], p["identity"], p["key"]
        model = models[cell, identity]
        if key in model:
            raise ValueError("duplicate model decision on the same opportunity")
        is_baseline = p.get("baseline", False)
        if baseline_ids.setdefault((cell, identity), is_baseline) != is_baseline:
            raise ValueError("one model identity cannot be both a baseline and a challenger")
        model[key] = (p, outcomes.get(fingerprint, {"status": "unresolved", "truth": None, "net_cents": None}))
    cells = []
    for (cell, identity), decisions in sorted(models.items(), key=lambda kv: str(kv[0])):
        protocol, outcome_id, family, side, horizon, target = cell
        model_id, model_digest = identity
        rows = list(decisions.values())
        bands, regimes = defaultdict(list), defaultdict(list)
        for p, o in rows:
            bands[p["price_band"]].append((p, o))
            regimes[p["regime"]].append((p, o))
        report = {"protocol_sha256": protocol, "outcome_id": outcome_id, "family": family,
                  "side": side, "horizon_s": horizon, "target": target, "model_id": model_id,
                  "model_digest": model_digest, "baseline": baseline_ids[cell, identity],
                  "overall": _summarize(rows), "by_price_band": {k: _summarize(v) for k, v in sorted(bands.items())},
                  "by_regime": {k: _summarize(v) for k, v in sorted(regimes.items())}}
        if not report["baseline"]:
            report["paired_baselines"] = [
                {"model_id": other[0], "model_digest": other[1], **_paired(decisions, models[cell, other])}
                for existing, other in sorted(baseline_ids, key=str)
                if existing == cell and baseline_ids[existing, other]
            ]
        if family == "flip":
            report["reversal_warnings"] = _flip(rows)
        cells.append(report)
    return {"format": "road90-phase2-scorecard.v1", "mode": "research_only", "as_of": as_of, "models": cells}


def read_pinned_ledger(path: Path, digest: str, *, as_of, window, protocol_sha256):
    """Read one explicitly approved and bounded immutable export, without writes."""
    _digest(digest, "ledger digest")
    if path.is_symlink() or not path.is_file():
        raise ValueError("ledger must be a regular file")
    if not isinstance(window, (tuple, list)) or len(window) != 2:
        raise ValueError("approved evaluation scope is required")
    start, end = (_number(x, "scope boundary", minimum=NEW_SCOPE_START, maximum=as_of) for x in window)
    if start >= end:
        raise ValueError("invalid evaluation scope")
    _digest(protocol_sha256, "protocol_sha256")
    with path.open("rb") as handle:
        raw = handle.read(MAX_LEDGER_BYTES + 1)
    if len(raw) > MAX_LEDGER_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError("ledger size limit or export digest mismatch")
    return score_records((json.loads(line) for line in raw.splitlines() if line.strip()), as_of=as_of,
                         window=(start, end), protocol_sha256=protocol_sha256)
