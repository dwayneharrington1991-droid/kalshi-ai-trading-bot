"""Before-and-after table from the outcome ledger ONLY (DEVELOPMENT ONLY).

Inputs: (1) an append-only ledger (research_road90_ledger JSONL) and (2) baseline definitions, a JSON list of
{"name", "before_model_id", "after_model_id"}. Nothing else is read: no dataset, bundle or market data.

Matching: a prediction from `before_model_id` is paired with one from `after_model_id` only when both share the same
(market, side, decision_t, horizon_s, target), so both sides face the same decision. Outcomes come from the ledger;
unresolved, expired and not_filled stay in the denominator, as in the ledger scoreboard. Pairs with fewer than
MIN_PAIRS matched predictions are reported as INSUFFICIENT and get no difference.
Refuses to run if the ledger fails digest verification.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ledger as L  # noqa: E402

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


def _key(p):
    return (p["market"], p["side"], p["decision_t"], p["horizon_s"], p["target"])


def _rate(counts, n):
    return None if n == 0 else round(counts["hit"] / n, 4)


def build(ledger_path: Path, baselines: list) -> dict:
    ok, problems = L.verify(ledger_path)
    if not ok:
        raise ValueError(f"ledger failed verification: {problems[:3]}")
    recs = L.read(ledger_path)
    preds = [r for r in recs if r["kind"] == "prediction"]
    outs = {r["prediction_sha256"]: r for r in recs if r["kind"] == "outcome"}
    rows = []
    for b in baselines:
        before = {}
        after = {}
        for p in preds:
            if p["model_id"] == b["before_model_id"]:
                before.setdefault(_key(p), []).append(p)
            elif p["model_id"] == b["after_model_id"]:
                after.setdefault(_key(p), []).append(p)
        matched_keys = sorted(set(before) & set(after))
        counts = {"before": {s: 0 for s in STATUSES}, "after": {s: 0 for s in STATUSES}}
        n_pairs = 0
        for k in matched_keys:
            # one prediction per side per key; duplicates are counted, not silently dropped
            for side_name, side_map in (("before", before), ("after", after)):
                for p in side_map[k]:
                    o = outs.get(p["sha256"])
                    status = o["status"] if o else "unresolved"
                    counts[side_name][status] += 1
            n_pairs += min(len(before[k]), len(after[k]))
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
