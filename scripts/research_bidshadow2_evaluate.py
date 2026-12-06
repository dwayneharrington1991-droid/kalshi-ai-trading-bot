"""Read-only registered BIDSHADOW-2 replay against matched bid persistence."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from research_scalp import num
from research_sledgehammer_cohort import pinned_json, utc_now
from research_xex import cluster_ci
from scripts import scalp_bidshadow as bid_logic, scalp_bidshadow_study as adapter, scalp_bidshadow_v2 as recorder


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def evaluate(ledger, checksum, spec, *, now=utc_now):
    if spec["schema"] != "bidshadow2-study.v1" or spec["mode"] != "shadow_only":
        raise ValueError("not a registered BIDSHADOW-2 study")
    start, end = (adapter._epoch(spec[k]) for k in ("start", "end"))
    if now() < end:
        raise ValueError("registered study is still sealed")
    if not adapter._epoch(spec["registered_at"]) < start < end or start % 900 or end % 900:
        raise ValueError("invalid study window")
    if not spec["protected_windows"]:
        raise ValueError("protected-window inventory missing")
    for window in spec["protected_windows"].values():
        lo, hi = map(adapter._epoch, window)
        if not lo < hi or start < hi and lo < end:
            raise ValueError("study overlaps protected window")
    files = {"adapter": adapter.__file__, "recorder": recorder.__file__, "bid_logic": bid_logic.__file__}
    if spec["code_sha256"] != {key: sha(path) for key, path in files.items()}:
        raise ValueError("registered BIDSHADOW-2 code differs")
    if (ledger.is_symlink() or not ledger.is_file() or ledger.stat().st_size > recorder.MAX_LEDGER_BYTES
            or any(Path(str(ledger) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))
            or sha(ledger) != checksum):
        raise ValueError("use a checksum-pinned standalone ledger snapshot")
    predicted, matched = Counter(), Counter()
    reasons, pair, bands = Counter(), defaultdict(lambda: [0., 0]), defaultdict(Counter)
    total_error = baseline_error = 0.
    covered = 0
    with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        identity = db.execute("SELECT value FROM bidshadow_meta WHERE key='artifact_sha256'").fetchone()
        if identity is None or identity[0] != spec["artifact_sha256"]:
            raise ValueError("ledger artifact differs from registration")
        slots = db.execute("SELECT COUNT(*) FROM bidshadow_slots WHERE ts>=? AND ts<?", (start, end)).fetchone()[0]
        for row in db.execute("SELECT * FROM bidshadow_decisions ORDER BY id"):
            status, ticker = row["status"], row["ticker"]
            if (num(row["prediction_ts"], start, end) is None or row["prediction_ts"] == end
                    or row["artifact_sha256"] != spec["artifact_sha256"]):
                raise ValueError("out-of-study decision or inconsistent artifact identity")
            if status not in {"PENDING", "MISSED_ENTRY", "UNOBSERVED", "OBSERVED"}:
                raise ValueError("unknown outcome state")
            ask = num(row["ask"], .0001, .9999)
            bid = num(row["bid"], .0001, .9999)
            if ask is None or bid is None or ask < bid:
                raise ValueError("invalid archived executable decision quote")
            if status in {"OBSERVED", "UNOBSERVED"}:
                lock = num(row["d"], 0, 899)
                if (lock is None or num(row["entry"], 0.0001, ask) is None
                        or num(row["entry_t"], lock + bid_logic.DELAY_S,
                               lock + bid_logic.DELAY_S + bid_logic.FILL_WINDOW_S) is None):
                    raise ValueError("inconsistent executed entry evidence")
            band = "below_20" if ask < .20 else "20_65" if ask <= .65 else "66_70" if ask <= .70 else "above_70"
            predicted[status] += 1
            if row["outcome_reason"]:
                reasons[row["outcome_reason"]] += 1
            bands[band]["predictions"] += 1
            if status != "OBSERVED":
                if row["future_bid"] is not None:
                    raise ValueError("unobserved decision carries a future bid")
                continue
            lo, point, hi = (num(row[k], 0, 1) for k in ("q10", "q50", "q90"))
            outcome = num(row["future_bid"], .0001, .9999)
            if None in (lo, point, hi, outcome) or not lo <= point <= hi:
                raise ValueError("invalid archived interval or outcome")
            err, base = abs(point - outcome), abs(bid - outcome)
            total_error += err
            baseline_error += base
            covered += lo <= outcome <= hi
            pair[ticker][0] += err - base
            pair[ticker][1] += 1
            matched[ticker] += 1
            bands[band].update({"observed": 1, "bid_persistence_abs_error": base, "median_abs_error": err})
    if sha(ledger) != checksum:
        raise ValueError("ledger changed while evaluating")
    n = sum(matched.values())
    return {"status": "BIDSHADOW2_REGISTERED_SCORE", "mode": "shadow_only", "slots": slots,
            "prediction_outcomes": dict(predicted), "terminal_reasons": dict(reasons), "observed_markets": len(matched),
            "scoring_coverage": n / sum(predicted.values()) if predicted else None,
            "matched_median_mae": total_error / n if n else None, "matched_bid_persistence_mae": baseline_error / n if n else None,
            "market_clustered_mae_delta95": cluster_ci(pair), "observed_interval_coverage": covered / n if n else None,
            "by_decision_ask": {key: dict(value) for key, value in bands.items()},
            "independent_exit_quote_replay": "NOT_AVAILABLE_FROM_LEDGER_ONLY"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("registration", "snapshot"):
        ap.add_argument(f"--{key}", type=Path, required=True)
        ap.add_argument(f"--{key}-sha256", required=True)
    args = ap.parse_args()
    try:
        spec = pinned_json(args.registration, args.registration_sha256)
        print(json.dumps(evaluate(args.snapshot, args.snapshot_sha256, spec), allow_nan=False))
    except (KeyError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
