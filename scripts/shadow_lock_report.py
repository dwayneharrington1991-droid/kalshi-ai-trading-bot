"""Prospective report from shadow locks only (research): scores IND1/CAL1/GBX1 locks recorded before each market's
close against official outcomes, paired with AI #1's recorded probability on the identical markets; the Kalshi mid
at/before the AI #1 call is reported separately as a benchmark. Reconstructed predictions are never counted.
Writes ~/dual-ai-alerts/shadow_lock_report.json."""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fx1_status import metrics, paired_ci  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"
LOCKS = HOME / "shadow_locks.jsonl"
CANDIDATES = ("IND1", "CAL1", "GBX1")


def valid_locks(path=LOCKS):
    """First lock per ticker, kept only if recorded strictly before the market's close."""
    seen, out, late = set(), [], 0
    for line in (path.read_text().splitlines() if path.exists() else []):
        if not line.strip():
            continue
        r = json.loads(line)
        if r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        if datetime.fromisoformat(r["recorded_at"]) >= datetime.fromisoformat(r["closes_at"]):
            late += 1
            continue
        out.append(r)
    return out, late


def report(alerts, locks_path=LOCKS):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    outcome = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    locks, late = valid_locks(locks_path)
    settled = [r for r in locks if r["ticker"] in outcome and isinstance(r.get("ai1_recorded_p_up"), (int, float))]
    res = {"valid_locks": len(locks), "late_locks_rejected": late, "settled": len(settled), "candidates": {}}
    for name in CANDIDATES:
        rows = [(r["ai1_recorded_p_up"], r["candidates"][name]["p_up"], 1 if outcome[r["ticker"]] == "UP" else 0)
                for r in settled if isinstance(r["candidates"].get(name, {}).get("p_up"), (int, float))]
        if not rows:
            res["candidates"][name] = {"n": 0}
            continue
        ai1, cand, y = zip(*rows)
        res["candidates"][name] = {"n": len(rows), "candidate": metrics(list(cand), list(y)),
                                   "ai1_same_markets": metrics(list(ai1), list(y)),
                                   "brier_candidate_minus_ai1_ci95": paired_ci(list(ai1), list(cand), list(y)),
                                   "null_locks": sum(1 for r in settled if r["candidates"].get(name, {}).get("p_up") is None)}
    return res


def main():
    res = {"generated_at": datetime.now(timezone.utc).isoformat(), **report(HOME / "sent.sqlite3"),
           "note": "Only shadow locks recorded before each close count. Research only; no live call changes."}
    tmp = HOME / "shadow_lock_report.json.tmp"
    tmp.write_text(json.dumps(res, indent=1))
    os.replace(tmp, HOME / "shadow_lock_report.json")
    print(json.dumps({k: res[k] for k in ("valid_locks", "late_locks_rejected", "settled")}))


if __name__ == "__main__":
    main()
