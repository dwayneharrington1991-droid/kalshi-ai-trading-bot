"""Evaluate a mature private BIDSHADOW-1 snapshot with the frozen scoring rule."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path

from research_scalp import num
from research_sledgehammer_cohort import pinned_json, utc_now
from research_xex import cluster_ci
from scripts import scalp_bidshadow as frozen


INSTALL_COMMIT = "8281563cad54daa69b464dcbb6299ff8873b93f2"
REGISTERED_AT = datetime.fromisoformat("2026-12-05T22:30:00+00:00").timestamp()
END = datetime.fromisoformat("2026-12-08T00:00:00+00:00").timestamp()
OUTCOMES = {"observed", "missed_entry", "unobserved"}


def bounds(receipt, now):
    if now < END:
        raise ValueError("BIDSHADOW-1 sealed until its registered end")
    start = num(receipt.get("installed_at"), REGISTERED_AT, END)
    capture = num(receipt.get("captured_at"), END, now)
    if (receipt["schema"] != "bidshadow1-private-snapshot.v1" or receipt["installed_commit"] != INSTALL_COMMIT
            or receipt["artifact_sha256"] != frozen.ARTIFACT_SHA or start is None or start == END or capture is None):
        raise ValueError("need the registered 8281563 installation and mature snapshot receipt")
    return start, END


def score(rows, start, end):
    accepted = {}
    active = {}
    matched = {}
    audit = Counter()
    for row in rows:
        kind = row["kind"]
        ticker, side, decision = row["ticker"], row["side"], num(row["d"], 0, 899)
        if not isinstance(ticker, str) or not ticker.startswith("KXBTC15M-") or side not in frozen.SIDES or decision is None:
            raise ValueError("invalid recorded BIDSHADOW identity")
        exact = ticker, side, decision
        slot = ticker, side, int(decision // frozen.STEP_S)
        if kind == "prediction":
            ts = num(row["ts"])
            if ts is None:
                raise ValueError("invalid prediction lock time")
            if not start <= ts < end:
                audit["outside_window_predictions"] += 1
                active.pop(exact, None)
                continue
            if (row["artifact_sha256"] != frozen.ARTIFACT_SHA or row["delay_s"] != frozen.DELAY_S
                    or row["horizon_s"] != frozen.HORIZON_S):
                raise ValueError("prediction differs from the registered model or horizon")
            bid, ask = (num(row[k], .0001, .9999) for k in ("bid", "ask"))
            low, mid, high = (num(row[k], 0, 1) for k in ("q10", "q50", "q90"))
            if None in (bid, ask, low, mid, high) or bid > ask or not low <= mid <= high:
                raise ValueError("invalid decision quote or quantiles")
            if slot in accepted:
                audit["duplicate_slot_predictions"] += 1
                # Exact-key reuse after restart cannot restore a lost earlier outcome.
                active[exact] = None
                continue
            accepted[slot] = (bid, ask, low, mid, high)
            active[exact] = slot
            continue
        if kind != "outcome" or row["status"] not in OUTCOMES:
            raise ValueError("unknown recorder event or outcome")
        slot = active.get(exact)
        if slot is None:
            audit["unpaired_outcomes"] += 1
            continue
        if slot in matched:
            raise ValueError("conflicting or repeated outcome for retained prediction")
        status = row["status"]
        bid = num(row["future_bid"], .0001, .9999)
        paid = num(row.get("entry"), .0001, accepted[slot][1] + 1e-9)
        fill = num(row.get("entry_t"), decision + frozen.DELAY_S - .001,
                   decision + frozen.DELAY_S + frozen.FILL_WINDOW_S + .001)
        if ((status == "observed" and (bid is None or paid is None or fill is None))
                or (status != "observed" and row["future_bid"] is not None)):
            raise ValueError("invalid matched entry or outcome")
        matched[slot] = status, bid

    counts = Counter()
    errors = defaultdict(lambda: [0., 0])
    num_scored = covered = 0
    model_loss = baseline_loss = 0.
    for slot, (current, _, low, mid, high) in accepted.items():
        status, bid = matched.get(slot, ("lost_restart", None))
        counts[status] += 1
        if status != "observed":
            continue
        err, base = abs(bid - mid), abs(bid - current)
        model_loss += err
        baseline_loss += base
        covered += low <= bid <= high
        num_scored += 1
        errors[slot[0]][0] += err - base
        errors[slot[0]][1] += 1
    ci = cluster_ci(errors)
    return {"status": "BIDSHADOW1_REGISTERED_PRICE_SCORE", "predictions": len(accepted), "outcomes": dict(counts),
            "audit": dict(audit), "observed_markets": len(errors), "observed": num_scored,
            "forecast_mae": model_loss / num_scored if num_scored else None,
            "persistence_mae": baseline_loss / num_scored if num_scored else None,
            "observed_interval_coverage": covered / num_scored if num_scored else None,
            "paired_mae_delta95": ci, "meets_registered_rule": ci is not None and ci[1] < 0,
            "exit_receipt_independently_verifiable": False}


def evaluate(path, receipt, *, now=utc_now):
    start, end = bounds(receipt, now())
    if (path.is_symlink() or not path.is_file() or path.stat().st_size != receipt["bytes"]
            or not 0 < receipt["bytes"] <= frozen.MAX_OUT_BYTES):
        raise ValueError("snapshot must be a bounded standalone copy")
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        if digest != receipt["sha256"]:
            raise ValueError("snapshot digest mismatch")
        file.seek(0)
        result = score((json.loads(line) for line in file), start, end)
        file.seek(0)
        if hashlib.file_digest(file, "sha256").hexdigest() != digest:
            raise ValueError("snapshot changed during evaluation")
    return {**result, "snapshot_sha256": digest, "installed_at": start, "exclusive_end": end}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--receipt-sha256", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(evaluate(args.snapshot, pinned_json(args.receipt, args.receipt_sha256)), allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
