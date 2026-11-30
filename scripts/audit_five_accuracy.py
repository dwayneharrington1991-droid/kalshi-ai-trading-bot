"""Recount five dashboard calls from a private alert-ledger export."""

import argparse
import hashlib
import json
import math
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from opening_research_evidence import _table, _ts, diagnostics, official_settlements, probability, reader

FINAL = ("COMBINED CALL", "AI #1", "AI #2", "MINUTE-6 FINAL")
FIRST6 = "FIRST 6 MIN"
MODELS = ("COMBINED CALL", "AI #1", "AI #2", FIRST6, "MINUTE-6 FINAL")
SCHEMA = "five-line-accuracy-audit-v1"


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


def _optional(db, table, *names):
    present = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    return ",".join(name if name in present else "NULL" for name in names)


def official_export(path, expected_sha):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("official settlement export SHA-256 mismatch")
    results = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        ticker, outcome = row["ticker"], row["outcome"]
        opening, close, observed = (_ts(row[key]) for key in ("opens_at", "closes_at", "observed_at"))
        if (not isinstance(ticker, str) or not ticker or ticker in results
                or outcome not in ("UP", "DOWN") or None in (opening, close, observed)
                or opening.timestamp() % 900 or close != opening + timedelta(minutes=15) or observed < close):
            raise ValueError("invalid or duplicate official settlement")
        results[ticker] = (opening, outcome)
    if not results:
        raise ValueError("official settlement export is empty")
    return results


def dashboard_differences(report, snapshot):
    if not isinstance(snapshot, dict):
        return {"status": "DASHBOARD_UNAVAILABLE"}
    scoreboard = snapshot.get("scoreboard7", snapshot)
    if not isinstance(scoreboard, dict) or not isinstance(scoreboard.get("models"), dict):
        return {"status": "DASHBOARD_UNAVAILABLE"}
    timing = scoreboard.get("window", {})
    if not isinstance(timing, dict):
        return {"status": "WINDOW_MISMATCH"}
    if [_ts(timing.get(k)) for k in ("start", "end")] != [_ts(v) for v in report["window"]]:
        return {"status": "WINDOW_MISMATCH"}
    display_at, evidence_at = _ts(snapshot.get("generated_at")), _ts(report.get("evidence_as_of"))
    if display_at is None or evidence_at is None:
        return {"status": "AS_OF_UNPROVED"}
    if display_at != evidence_at:
        return {"status": "AS_OF_MISMATCH"}
    differences = {}
    for name, observed in report["models"].items():
        shown = scoreboard.get("models", {}).get(name)
        if not isinstance(shown, dict):
            differences[name] = {"status": "MISSING_DASHBOARD_ROW"}
            continue
        cells = {}
        for field in ("correct", "wrong", "wait", "missing", "eligible", "accuracy", "coverage"):
            actual = observed[field]
            if field in ("accuracy", "coverage") and actual is not None:
                actual = round(actual, 1)
            if field not in shown or shown[field] != actual:
                cells[field] = {"dashboard": shown.get(field), "audit": actual}
        if cells:
            differences[name] = cells
    return {"status": "DIFFERENCES" if differences else "MATCH", "models": differences}


def audit(db, start, end, *, official=None, dashboard=None, now=None, as_of=None):
    if start >= end:
        raise ValueError("start must precede end")
    settlements = official_settlements(db)
    if as_of is not None:
        settlements = {ticker: row for ticker, row in settlements.items() if row[2] <= as_of}
    settlement_counts = Counter()
    if official is not None:
        accepted = {}
        for ticker, row in settlements.items():
            if not start <= row[0] < end:
                continue
            if ticker not in official:
                settlement_counts["missing_in_official_export"] += 1
            elif official[ticker] != row[:2]:
                settlement_counts["conflicting_official_outcome"] += 1
            else:
                accepted[ticker] = row
        settlement_counts["official_without_eligible_ledger_result"] = sum(
            start <= result[0] < end and ticker not in settlements for ticker, result in official.items())
        settlement_counts["matched"] = len(accepted)
        settlements = accepted
    open_fields = _optional(db, "openings", "claimed_at", "combined_up", "live_up", "challenger_up")
    first_fields = _optional(db, "first6", "p_up", "version")
    openings, dup_open = _unique(db, "SELECT ticker,opens_at,closes_at,generated_at,kind,combined,live,challenger,"
                                f"{open_fields} FROM openings")
    minute6, dup_m6 = _unique(db, "SELECT ticker,opens_at,closes_at,locked_at,cutoff,direction,payload FROM minute6")
    first6, dup_f6 = _unique(db, f"SELECT ticker,opens_at,locked_at,reference_open,direction,{first_fields} FROM first6")
    f6_results, dup_ref = _unique(db, "SELECT ticker,opens_at,reference_open,reference_6m,outcome,recorded_at FROM first6_outcomes")
    model_ids = (_unique(db, "SELECT ticker,model,recorded_at FROM opening_models")[0]
                 if _table(db, "opening_models") else {})
    scores = {name: Counter(correct=0, wrong=0, wait=0, missing=0) for name in MODELS}
    observations = {name: [] for name in MODELS}
    versions = {name: Counter() for name in MODELS}
    probability_issues = {name: Counter(missing=0, invalid=0) for name in MODELS}
    timing, exclusions = Counter(), Counter()

    def record(name, prediction, outcome):
        if prediction is None:
            _score(scores[name], None, outcome)
            probability_issues[name]["missing"] += 1
            return
        call, p, version = prediction
        if call not in ("UP", "DOWN", "WAIT", None):
            exclusions[f"invalid_call:{name}"] += 1
            call = None
        _score(scores[name], call, outcome)
        if call is not None:
            versions[name][version if isinstance(version, str) and version.strip() else "UNKNOWN"] += 1
        if p is None:
            probability_issues[name]["missing"] += 1
        elif not probability(p):
            probability_issues[name]["invalid"] += 1
        elif call is not None:
            observations[name].append((p, int(outcome == "UP")))
        else:
            probability_issues[name]["missing"] += 1

    for market, (opening, outcome, settled_at) in settlements.items():
        if not start <= opening < end:
            continue
        close = opening + timedelta(minutes=15)
        calls = {}
        if market in openings:
            opens, closes, made, kind, combined, ai1, ai2, claimed, comb_p, ai1_p, ai2_p = openings[market]
            at, claim = _ts(made), _ts(claimed)
            if (_ts(opens) == opening and _ts(closes) == close and at is not None
                    and opening <= at < close and (claimed is None or (claim is not None and at <= claim < close))
                    and (as_of is None or (claim or at) <= as_of)):
                timing["exact_open_unproved" if (claim or at) == opening else "after_open"] += 1
                model, identified = model_ids.get(market, (None, None))
                model_at = _ts(identified)
                if model_at is None or not at <= model_at < close or (as_of is not None and model_at > as_of):
                    model = None
                calls["AI #1"] = (ai1, ai1_p, model)
                if kind == "READY":
                    calls.update({"AI #2": (ai2, ai2_p, None), "COMBINED CALL": (combined, comb_p, None)})
            else:
                exclusions["invalid_opening_clock"] += 1
        if market in minute6:
            opens, closes, lock, cutoff, direction, payload = minute6[market]
            at = _ts(lock)
            try:
                recorded = json.loads(payload or "{}")
                eligible = recorded.get("eligible", 0)
            except (ValueError, TypeError, AttributeError):
                eligible = 0
            if (_ts(opens) == opening and _ts(closes) == close and at is not None
                    and _ts(cutoff) == opening + timedelta(minutes=6)
                    and opening + timedelta(minutes=6) <= at <= opening + timedelta(minutes=7)
                    and type(eligible) is int and eligible >= 2 and at < settled_at):
                calls["MINUTE-6 FINAL"] = (direction, recorded.get("consensus_p_up_average"), recorded.get("version"))
            else:
                exclusions["invalid_or_ineligible_minute6"] += 1
        for name in FINAL:
            record(name, calls.get(name), outcome)
    for market, (opens, ref0, ref6, outcome, when) in f6_results.items():
        opening, at = _ts(opens), _ts(when)
        if opening is None or not start <= opening < end:
            continue
        if (opening.timestamp() % 900 or at is None or at < opening + timedelta(minutes=6)
                or (as_of is not None and at > as_of)
                or not _price(ref0) or not _price(ref6) or outcome not in ("UP", "DOWN")
                or (ref6 > ref0 and outcome != "UP") or (ref6 < ref0 and outcome != "DOWN") or ref6 == ref0):
            exclusions["unscorable_first6_reference"] += 1
            continue
        call = None
        if market in first6:
            opened, locked, original, direction, p, version = first6[market]
            lock = _ts(locked)
            if (_ts(opened) == opening and lock is not None
                    and opening <= lock < opening + timedelta(minutes=6) and original == ref0):
                timing["first6_exact_open_unproved" if lock == opening else "first6_after_open"] += 1
                call = direction, p, version
        record(FIRST6, call, outcome)
    for name, counts in scores.items():
        n = counts["right_or_wrong"] = counts["correct"] + counts["wrong"]
        total = counts["eligible"] = n + counts["wait"] + counts["missing"]
        counts["accuracy_pct"] = 100 * counts["correct"] / n if n else None
        counts["coverage_pct"] = 100 * n / total if total else None
        counts["accuracy"], counts["coverage"] = counts["accuracy_pct"], counts["coverage_pct"]
        pairs = observations[name]
        p, y = zip(*pairs) if pairs else ((), ())
        counts["probability_metrics"] = {"n": len(pairs), **probability_issues[name], **diagnostics(p, y),
                                         "brier": sum((v - o) ** 2 for v, o in pairs) / len(pairs) if pairs else None}
        counts["recorded_model_versions"] = versions[name]
    evidence = ("LEDGER_ONLY" if official is None else
                "INDEPENDENT_EXPORT_MATCHED" if settlements else "NO_MATCHED_SETTLEMENTS")
    report = {"schema": SCHEMA, "last_updated": (now or datetime.now(timezone.utc)).isoformat(),
            "evidence_as_of": as_of.isoformat() if as_of is not None else None,
            "settlement_evidence": evidence,
            "settlement_reconciliation": settlement_counts,
            "window": [start.isoformat(), end.isoformat()], "models": scores, "recorded_timing": timing,
            "exclusions": exclusions, "duplicate_market_records": {
                "openings": dup_open, "minute6": dup_m6, "first6": dup_f6, "first6_outcomes": dup_ref}}
    if dashboard is not None:
        report["dashboard_reconciliation"] = dashboard_differences(report, dashboard)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--official-jsonl", type=Path)
    parser.add_argument("--official-sha256")
    parser.add_argument("--dashboard-json", type=Path)
    parser.add_argument("--as-of", help="Ledger evidence cutoff with an explicit UTC offset")
    args = parser.parse_args()
    start, end = _ts(args.start), _ts(args.end)
    if start is None or end is None:
        parser.error("timestamps must have UTC offsets")
    if bool(args.official_jsonl) != bool(args.official_sha256):
        parser.error("supply both official export and its authenticated checksum")
    official = official_export(args.official_jsonl, args.official_sha256) if args.official_jsonl else None
    dashboard = json.loads(args.dashboard_json.read_bytes()) if args.dashboard_json else None
    snapshot_at = _ts(dashboard.get("generated_at")) if isinstance(dashboard, dict) else None
    as_of = _ts(args.as_of) if args.as_of else snapshot_at
    if args.as_of and as_of is None:
        parser.error("as-of must include a UTC offset")
    with closing(reader(args.ledger)) as db:
        print(json.dumps(audit(db, start, end, official=official, dashboard=dashboard, as_of=as_of),
                         indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
