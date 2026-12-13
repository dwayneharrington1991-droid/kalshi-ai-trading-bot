"""Before-and-after table from the outcome ledger ONLY (DEVELOPMENT ONLY).

Inputs: (1) a digest-bearing target-hit ledger (legacy or current v2 JSONL) and (2) baseline definitions, a JSON list of
{"name", "before_model_id", "after_model_id"}. Nothing else is read: no dataset, bundle or market data.

Matching: a prediction from `before_model_id` is paired with one from `after_model_id` only when both share the same
(market, side, decision_t, horizon_s, entry_ask, target), so both sides face the same decision. Outcomes come from the ledger;
unresolved, expired and not_filled stay in the denominator, as in the ledger scoreboard. Pairs with fewer than
MIN_PAIRS matched predictions are reported as INSUFFICIENT and get no difference.
Refuses to run if the ledger fails digest verification.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

MIN_PAIRS = 100
STATUSES = ("hit", "missed", "expired", "unresolved", "not_filled")


def load_baselines(path: Path) -> list:
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(spec, list):
        raise ValueError("baseline definitions must be a JSON list")
    for b in spec:
        for k in ("name", "before_model_id", "after_model_id"):
            if not b.get(k):
                raise ValueError(f"baseline definition missing {k}")
    return spec


def _verified_records(path: Path) -> list:
    """Read digest-bearing target-hit records without rewriting either ledger format."""
    if not path.exists():
        return []
    try:
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        predictions, outcomes = {}, set()
        for record in records:
            body = {key: value for key, value in record.items() if key != "sha256"}
            digest = record.get("sha256")
            encodings = ({}, {"separators": (",", ":")})
            if not any(hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False, **options)
                                      .encode("utf-8")).hexdigest() == digest for options in encodings):
                raise ValueError("digest mismatch")
            if record.get("kind") == "prediction":
                if digest in predictions:
                    raise ValueError("duplicate prediction")
                if not isinstance(record["model_id"], str) or not record["model_id"]:
                    raise ValueError("invalid model identity")
                for key in ("decision_t", "horizon_s", "entry_ask", "target", "probability"):
                    if not _finite_number(record[key]):
                        raise ValueError(f"invalid {key}")
                if (record["horizon_s"] <= 0
                        or any(not 0 <= record[key] <= 1 for key in ("entry_ask", "target", "probability"))):
                    raise ValueError("invalid horizon, price or probability")
                _key(record)
                predictions[digest] = record
            elif record.get("kind") == "outcome":
                parent = record["prediction_sha256"]
                pred = predictions.get(parent)
                if pred is None or parent in outcomes:
                    raise ValueError("unmatched or duplicate outcome")
                through = record["observed_through"]
                if (record["status"] not in STATUSES or not _finite_number(through)
                        or through < pred["decision_t"] + pred["horizon_s"]):
                    raise ValueError("invalid outcome or horizon not observed")
                outcomes.add(parent)
            else:
                raise ValueError("unknown target-hit record format")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"ledger failed verification: {exc}") from exc
    return records


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _key(p):
    market, side = p["market"], p["side"]
    if not isinstance(market, str) or not market or not isinstance(side, str) or not side:
        raise ValueError("invalid market or side")
    scope = tuple(p.get(field, "") for field in ("protocol_sha256", "outcome_id", "target_mode"))
    if any(not isinstance(value, str) for value in scope):
        raise ValueError("invalid prediction scope")
    return (market, side, p["decision_t"], p["horizon_s"], p["entry_ask"], p["target"], *scope)


def _rate(counts, n):
    return None if n == 0 else round(counts["hit"] / n, 4)


def build(ledger_path: Path, baselines: list) -> dict:
    recs = _verified_records(ledger_path)
    preds = [r for r in recs if r["kind"] == "prediction"]
    outs = {r["prediction_sha256"]: r for r in recs if r["kind"] == "outcome"}
    rows = []
    for b in baselines:
        before = {}
        after = {}
        versions = {}
        for p in preds:
            if p["model_id"] == b["before_model_id"]:
                destination = before
            elif p["model_id"] == b["after_model_id"]:
                destination = after
            else:
                continue
            version = p.get("model_digest")
            model_id = p["model_id"]
            if versions.setdefault(model_id, version) != version:
                raise ValueError("multiple model digests reuse one model id")
            key = _key(p)
            if key in destination:
                raise ValueError("ambiguous predictions for one model and opportunity")
            destination[key] = p
        matched_keys = sorted(set(before) & set(after))
        counts = {"before": {s: 0 for s in STATUSES}, "after": {s: 0 for s in STATUSES}}
        for k in matched_keys:
            for side_name, side_map in (("before", before), ("after", after)):
                o = outs.get(side_map[k]["sha256"])
                status = o["status"] if o else "unresolved"
                counts[side_name][status] += 1
        n_pairs = len(matched_keys)
        nb = sum(counts["before"].values())
        na = sum(counts["after"].values())
        row = {"name": b["name"], "before_model_id": b["before_model_id"], "after_model_id": b["after_model_id"],
               "matched_keys": len(matched_keys), "pairs": n_pairs,
               "before_n": nb, "after_n": na,
               "before_hit_rate": _rate(counts["before"], nb), "after_hit_rate": _rate(counts["after"], na),
               "status_counts": counts}
        if n_pairs < MIN_PAIRS:
            row["verdict"] = "INSUFFICIENT"
            row["difference_after_minus_before"] = None
        else:
            row["verdict"] = "COMPUTED"
            row["difference_after_minus_before"] = round(row["after_hit_rate"] - row["before_hit_rate"], 4)
        rows.append(row)
    return {"status": "development_only", "source": "ledger_records_and_baseline_definitions_only",
            "ledger_records": len(recs), "predictions": len(preds), "outcomes": len(outs),
            "min_pairs": MIN_PAIRS, "rows": rows}


def markdown(result: dict) -> str:
    lines = ["| Baseline | Before model | After model | Pairs | Before hit | After hit | After minus before | Verdict |",
             "|---|---|---|---|---|---|---|---|"]
    for r in result["rows"]:
        lines.append(f"| {r['name']} | {r['before_model_id']} | {r['after_model_id']} | {r['pairs']} | "
                     f"{r['before_hit_rate']} | {r['after_hit_rate']} | {r['difference_after_minus_before']} | {r['verdict']} |")
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ledger", type=Path)
    ap.add_argument("baselines", type=Path)
    a = ap.parse_args()
    res = build(a.ledger, load_baselines(a.baselines))
    print(json.dumps(res, indent=1))
    print()
    print(markdown(res))
