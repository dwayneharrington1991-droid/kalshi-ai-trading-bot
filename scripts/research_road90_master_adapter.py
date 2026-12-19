"""MASTER adapter: one EngineOutput per engine per side per recorded master_shadow row (research only).

Mapping, from the producer (scripts/scalp_master.py) and its identity record (engine_versions):
  tox    -> engine B (frozen TOXICITY model, digest = scalp_opportunity.MODEL_SHA)
  chart2 -> engine A (frozen CHART2 model, digest = scalp_opportunity.CHART2_SHA)
Skipped, and counted: mom (a fixed momentum transform, "not calibrated") and flow (a linear map of signed executed
flow). Neither is a registered engine model, and EngineOutput accepts only A–K and MASTER, so they are not relabelled.
UP maps to side "yes" and DOWN to side "no" (YES is UP, NO is DOWN).

Receipt time: the row's ts is the recorder's receipt time and is used as decision_t and input receipt. The row records
no separate emission time, so emitted_at equals decision_t; this is a stated simplification.
A row whose quote is not fresh abstains (stale_quote); a missing score abstains (engine_score_missing).
No MASTER probability is produced here. Combining engines needs matched targets and calibration (a later subtask).
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402
import research_road90_engine_a as A  # noqa: E402
import research_road90_engine_b as B  # noqa: E402

MAP = {"tox": ("B", B.MODEL_SHA256, 300), "chart2": ("A", A.MODEL_SHA256, 300)}
SKIPPED = ("mom", "flow")
SIDE = {"UP": "yes", "DOWN": "no"}
HANDOFF = HERE.parents[1] / "handoff" / "master_shadow_20261205.jsonl"


def read_rows(path: Path):
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def emit_row(row: dict, counts: Counter) -> list:
    out = []
    ts = float(row["ts"])
    fresh = bool(row.get("quote_fresh"))
    for side_key, side in SIDE.items():
        s = row["sides"][side_key]
        for key, (engine_id, digest, horizon) in MAP.items():
            score = (s.get("scores") or {}).get(key)
            common = dict(engine_id=engine_id, engine_version=f"master-shadow-row/{key}", model_digest=digest,
                          market_ticker=row["ticker"], side=side, decision_t=ts, emitted_at=ts,
                          input_receipts={"master_row": ts}, horizon_s=horizon)
            if not fresh:
                rec = I.make(**common, probability=None, abstain=True, abstain_reason="stale_quote")
                counts["abstain_stale_quote"] += 1
            elif score is None:
                rec = I.make(**common, probability=None, abstain=True, abstain_reason="engine_score_missing")
                counts["abstain_engine_score_missing"] += 1
            else:
                rec = I.make(**common, probability=float(score))
                counts["probability"] += 1
            out.append(rec)
        for key in SKIPPED:
            if (s.get("scores") or {}).get(key) is not None:
                counts[f"skipped_{key}_not_an_engine_model"] += 1
    return out


def run(path: Path = HANDOFF, limit=None):
    counts = Counter()
    records = []
    for i, row in enumerate(read_rows(path)):
        if limit is not None and i >= limit:
            break
        counts["rows"] += 1
        records.extend(emit_row(row, counts))
    return records, counts
