"""OF3 status (research only; 3-hourly runner). Appends receipt-proven records (scripts/export_of3_records.py) and
reports the frozen evaluator's AI A/B/C comparison once the pre-registered evaluation has enough rows.
Writes ~/dual-ai-alerts/of3_status.json atomically. Never changes production."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_of3_records as ex3  # noqa: E402
import of1_status as st  # noqa: E402

SPECS = HERE.parent / "research_artifacts" / "of3"
LABELS = {"recorded_baseline": "naive 50% reference", "price_only": "AI A — price only",
          "AI_B_walls": "AI B — + walls/book", "AI_C_walls_trades": "AI C — + walls + executed trades"}


def main():
    now = datetime.now(timezone.utc)
    out_dir = st.HOME / "of3"
    counts = ex3.export(st.HOME / "sent.sqlite3", st.HOME / "orderbook_research.sqlite3", out_dir)
    status = {"generated_at": now.isoformat(), "test": "OF3 (pre-registered 2026-11-29, receipt-proven)",
              "prospective_start": ex3.START.isoformat(), "targets": {},
              "note": "Shadow research only; nothing is promoted without approval."}
    for target in st.TARGETS:
        try:
            status["targets"][target] = st.summarise(target, counts[target], SPECS / f"spec_{target}.json",
                                                     out_dir / f"{target}.jsonl", now, labels=LABELS)
        except Exception as exc:
            status["targets"][target] = {"title": st.TARGETS[target], **counts.get(target, {}), "status": "ERROR",
                                         "reason": f"{type(exc).__name__}: {exc}"[:200], "models": {}}
    tmp = st.HOME / "of3_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1, default=str))
    os.replace(tmp, st.HOME / "of3_status.json")
    print(json.dumps({t: v["status"] + f" ({v.get('records', 0)} rec)" for t, v in status["targets"].items()}))


if __name__ == "__main__":
    main()
