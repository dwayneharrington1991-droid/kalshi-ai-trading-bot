"""Shadow lock (research only): record candidate opening probabilities BEFORE the outcome exists.

Run shortly after each quarter-hour opening (cron). For every READY opening in the alert ledger that opened within
the last LOOKBACK_S seconds and is not yet locked, compute IND1, CAL1 and GBX1 from inputs available at or before
the opening (the frozen AI #1 opening record; collector rows at/before the open) with the frozen, hash-pinned models,
and APPEND one line to ~/dual-ai-alerts/shadow_locks.jsonl with recorded_at. Lines are never rewritten. A lock
counts as prospective only if recorded_at is before the market's close (enforced again by the scorer).
Candidates whose inputs are incomplete are locked as null with a reason, never zero-filled.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "research_artifacts" / "cand2"))
import ind1_status  # noqa: E402
import cand2_status  # noqa: E402
from fit_cand2 import BTC, FLOW, flow_at  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"
LOCKS = HOME / "shadow_locks.jsonl"
LOOKBACK_S = 600
MODE = "PUBLIC MARKET DATA"


def locked_tickers(path=LOCKS):
    if not path.exists():
        return set()
    return {json.loads(line)["ticker"] for line in path.read_text().splitlines() if line.strip()}


def candidates(values, live_up, flow, models):
    out = {"IND1": {"p_up": None}, "CAL1": {"p_up": None}, "GBX1": {"p_up": None}}
    p = ind1_status.predict(values)
    out["IND1"] = {"p_up": p, "model": ind1_status.MODEL["model_id"]} if p is not None else {"p_up": None, "reason": "missing BTC inputs"}
    if isinstance(live_up, (int, float)):
        out["CAL1"] = {"p_up": cand2_status.cal1(models, live_up), "model": cand2_status.SPEC["models_sha256"][:16]}
    else:
        out["CAL1"]["reason"] = "AI #1 probability missing"
    if flow is None:
        out["GBX1"]["reason"] = "collector order flow incomplete at the opening"
    elif any(not isinstance(values.get(k), (int, float)) for k in BTC):
        out["GBX1"]["reason"] = "missing BTC inputs"
    else:
        import numpy as np
        x = np.array([[values[k] for k in BTC] + [flow[k] for k in FLOW]])
        out["GBX1"] = {"p_up": float(models["gbx1"].predict_proba(x)[0, 1]), "model": cand2_status.SPEC["models_sha256"][:16]}
    return out


def run(alerts, journal, flowdb, now=None, locks=LOCKS):
    now = now or datetime.now(timezone.utc)
    models = cand2_status.load_models()
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    f = sqlite3.connect(f"file:{flowdb}?mode=ro", uri=True, timeout=5)
    done = locked_tickers(locks)
    since = (now - timedelta(seconds=LOOKBACK_S)).isoformat()
    written = 0
    for t, opens, closes, live_up in a.execute(
            "SELECT ticker, opens_at, closes_at, live_up FROM openings WHERE kind='READY' AND opens_at>=? AND opens_at<=?",
            (since, now.isoformat())):
        if t in done or now >= datetime.fromisoformat(closes):
            continue
        r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        if not r:
            continue                                      # AI #1 record not frozen yet: try again next run
        values = (json.loads(r[0]).get("frozen_features") or {}).get("values") or {}
        flow = flow_at(f, datetime.fromisoformat(opens).timestamp())
        rec = {"ticker": t, "opens_at": opens, "closes_at": closes, "recorded_at": datetime.now(timezone.utc).isoformat(),
               "ai1_recorded_p_up": live_up, "candidates": candidates(values, live_up, flow, models)}
        with locks.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
            fh.flush(); os.fsync(fh.fileno())
        written += 1
    return written


if __name__ == "__main__":
    print(json.dumps({"locked": run(HOME / "sent.sqlite3", ind1_status.JOURNAL, HOME / "orderbook_research.sqlite3")}))
