"""OF2 status (research only; run by the 3-hourly research timer after OF1). Same frozen evaluator and decision
rule as OF1, extended executed-volume features (scripts/export_of2_records.py). Writes ~/dual-ai-alerts/of2_status.json
atomically. Never changes production; nothing is promoted without explicit approval."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_of2_records as ex2  # noqa: E402
import of1_status as st  # noqa: E402

SPECS = HERE.parent / "research_artifacts" / "of2"
LABELS = {"recorded_baseline": "AI A — current", "AI_B_walls": "AI B — + walls",
          "AI_C_flow": "AI C — + walls + executed volume (core)", "AI_C_flow_all": "AI C — + walls + executed volume (all windows)"}


def main():
    now = datetime.now(timezone.utc)
    out_dir = st.HOME / "of2"
    counts = ex2.export(st.HOME / "sent.sqlite3", st.HOME / "orderbook_research.sqlite3", out_dir)
    status = {"generated_at": now.isoformat(), "test": "OF2 (pre-registered 2026-11-28)",
              "prospective_start": ex2.START.isoformat(), "targets": {},
              "note": "Shadow research only. AI A is the unchanged production probability; nothing is promoted without approval."}
    for target in st.TARGETS:
        try:
            status["targets"][target] = st.summarise(target, counts[target], SPECS / f"spec_{target}.json",
                                                     out_dir / f"{target}.jsonl", now, labels=LABELS)
        except Exception as exc:                       # reported, never hidden
            status["targets"][target] = {"title": st.TARGETS[target], **counts.get(target, {}), "status": "ERROR",
                                         "reason": f"{type(exc).__name__}: {exc}"[:200], "models": {}}
    tmp = st.HOME / "of2_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1, default=str))
    os.replace(tmp, st.HOME / "of2_status.json")
    print(json.dumps({t: v["status"] + f" ({v.get('records', 0)} rec)" for t, v in status["targets"].items()}))


if __name__ == "__main__":
    main()
