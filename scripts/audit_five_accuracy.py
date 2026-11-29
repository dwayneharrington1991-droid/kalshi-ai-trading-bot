"""Recount five dashboard calls from a private alert-ledger export."""

import argparse
import json
import math
from collections import Counter
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from opening_research_evidence import _ts, official_settlements, reader

FINAL = ("COMBINED CALL", "AI #1", "AI #2", "MINUTE-6 FINAL")
FIRST6 = "FIRST 6 MIN"


def _unique(db, sql):
    rows, duplicates = {}, set()
    for market, *values in db.execute(sql):
        if market in rows:
            duplicates.add(market)
        rows[market] = values
    return {market: values for market, values in rows.items() if market not in duplicates}, len(duplicates)


def _score(counts, call, outcome):
    key = ("correct" if call == outcome else "wrong") if call in ("UP", "DOWN") else (
        "wait" if call == "WAIT" else "missing")
    counts[key] += 1


def _price(x):
    return type(x) in (float, int) and x > 0 and math.isfinite(x)


def audit(db, start, end):
    if start >= end:
        raise ValueError("start must precede end")
    settlements = official_settlements(db)
    openings, dup_open = _unique(db, "SELECT ticker,opens_at,closes_at,generated_at,kind,combined,live,challenger FROM openings")
    minute6, dup_m6 = _unique(db, "SELECT ticker,opens_at,closes_at,locked_at,cutoff,direction,payload FROM minute6")
    first6, dup_f6 = _unique(db, "SELECT ticker,opens_at,locked_at,reference_open,direction FROM first6")
    f6_results, dup_ref = _unique(db, "SELECT ticker,opens_at,reference_open,reference_6m,outcome,recorded_at FROM first6_outcomes")
    scores = {name: Counter(correct=0, wrong=0, wait=0, missing=0) for name in (*FINAL, FIRST6)}
    timing, exclusions = Counter(), Counter()
    for market, (opening, outcome, settled_at) in settlements.items():
        if not start <= opening < end:
            continue
        close = opening + timedelta(minutes=15)
        calls = {}
        if market in openings:
            opens, closes, made, kind, combined, ai1, ai2 = openings[market]
            at = _ts(made)
            if (_ts(opens) == opening and _ts(closes) == close and at is not None
                    and opening <= at < close):
                timing["exact_open" if at == opening else "after_open"] += 1
                calls.update({"AI #1": ai1, "AI #2": ai2 if kind == "READY" else None,
                              "COMBINED CALL": combined if kind == "READY" else None})
            else:
                exclusions["invalid_opening_clock"] += 1
        if market in minute6:
            opens, closes, lock, cutoff, direction, payload = minute6[market]
            at = _ts(lock)
            try:
                eligible = json.loads(payload or "{}").get("eligible", 0)
            except (ValueError, TypeError, AttributeError):
                eligible = 0
            if (_ts(opens) == opening and _ts(closes) == close and at is not None
                    and _ts(cutoff) == opening + timedelta(minutes=6)
                    and opening + timedelta(minutes=6) <= at <= opening + timedelta(minutes=7)
                    and type(eligible) is int and eligible >= 2 and at < settled_at):
                calls["MINUTE-6 FINAL"] = direction
            else:
                exclusions["invalid_or_ineligible_minute6"] += 1
        for name in FINAL:
            _score(scores[name], calls.get(name), outcome)
    for market, (opens, ref0, ref6, outcome, when) in f6_results.items():
        opening, at = _ts(opens), _ts(when)
        if opening is None or not start <= opening < end:
            continue
        if (opening.timestamp() % 900 or at is None or at < opening + timedelta(minutes=6)
                or not _price(ref0) or not _price(ref6) or outcome not in ("UP", "DOWN")
                or (ref6 > ref0 and outcome != "UP") or (ref6 < ref0 and outcome != "DOWN") or ref6 == ref0):
            exclusions["unscorable_first6_reference"] += 1
            continue
        call = None
        if market in first6:
            opened, locked, original, direction = first6[market]
            lock = _ts(locked)
            if (_ts(opened) == opening and lock is not None
                    and opening <= lock < opening + timedelta(minutes=6) and original == ref0):
                timing["first6_exact_open" if lock == opening else "first6_after_open"] += 1
                call = direction
        _score(scores[FIRST6], call, outcome)
    for counts in scores.values():
        n = counts["right_or_wrong"] = counts["correct"] + counts["wrong"]
        total = counts["eligible"] = n + counts["wait"] + counts["missing"]
        counts["accuracy_pct"] = 100 * counts["correct"] / n if n else None
        counts["coverage_pct"] = 100 * n / total if total else None
    return {"window": [start.isoformat(), end.isoformat()], "models": scores, "recorded_timing": timing,
            "exclusions": exclusions, "duplicate_market_records": {
                "openings": dup_open, "minute6": dup_m6, "first6": dup_f6, "first6_outcomes": dup_ref}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    args = parser.parse_args()
    start, end = _ts(args.start), _ts(args.end)
    if start is None or end is None:
        parser.error("timestamps must have UTC offsets")
    with closing(reader(args.ledger)) as db:
        print(json.dumps(audit(db, start, end), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
