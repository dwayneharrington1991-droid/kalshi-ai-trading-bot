"""Shadow lock (research only): record candidate opening probabilities BEFORE the outcome exists.

Run shortly after each quarter-hour opening (cron). For every READY opening in the alert ledger that opened within
the last LOOKBACK_S seconds and is not yet locked, compute IND1, CAL1 and GBX1 from inputs available at or before
the opening (the frozen AI #1 opening record; collector rows at/before the open) with the frozen, hash-pinned models,
and APPEND one line to ~/dual-ai-alerts/shadow_locks.jsonl with recorded_at. Lines are never rewritten. A lock
counts as prospective only if recorded_at is before the market's close (enforced again by the scorer).
Candidates whose inputs are incomplete are locked as null with a reason, never zero-filled.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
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
LOCK_VERSION = "lock-v2"                                  # v2 adds the timing audit fields below (v1 lines unchanged)


def last_flow_rows(db, opens_ts):
    """Newest collector row per venue at/before the opening (what GBX1's order-flow inputs could see)."""
    out = {}
    for v in ("coinbase", "kraken"):
        r = db.execute("SELECT max(ts) FROM book_seconds WHERE venue=? AND ts>? AND ts<=?", (v, opens_ts - 300, opens_ts)).fetchone()
        out[v] = datetime.fromtimestamp(r[0], timezone.utc).isoformat() if r and r[0] else None
    return out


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


def due_openings(a, j, since, now):
    """Openings to lock: READY rows in the alert ledger, plus openings whose AI #1 record is already frozen in the
    journal (indexed by opening time) but not yet written to the ledger, so the lock need not wait for Telegram."""
    seen = {}
    for t, opens, closes, live_up in a.execute(
            "SELECT ticker, opens_at, closes_at, live_up FROM openings WHERE kind='READY' AND opens_at>=? AND opens_at<=?",
            (since, now.isoformat())):
        seen[t] = (t, opens, closes, live_up, "ledger")
    q = datetime.fromisoformat(since)
    q = q.replace(minute=q.minute - q.minute % 15, second=0, microsecond=0)
    if q < datetime.fromisoformat(since):
        q += timedelta(minutes=15)                         # same window as the ledger query (opens_at >= since)
    while q <= now:
        for t, opens in j.execute("SELECT ticker, opens_at FROM opening_input_snapshots WHERE mode=? AND opens_at=? "
                                  "AND finalized=1", (MODE, q.isoformat())):
            if t not in seen:
                seen[t] = (t, opens, (datetime.fromisoformat(opens) + timedelta(minutes=15)).isoformat(), None, "journal")
        q += timedelta(minutes=15)
    return list(seen.values())


def run(alerts, journal, flowdb, now=None, locks=LOCKS, *, models=None):
    now = now or datetime.now(timezone.utc)
    if models is None:
        models = cand2_status.load_models()
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    f = sqlite3.connect(f"file:{flowdb}?mode=ro", uri=True, timeout=5)
    done = locked_tickers(locks)
    since = (now - timedelta(seconds=LOOKBACK_S)).isoformat()
    written = 0
    for t, opens, closes, live_up, source in due_openings(a, j, since, now):
        if t in done or now >= datetime.fromisoformat(closes):
            continue
        r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, t)).fetchone()
        if not r:
            continue                                      # AI #1 record not frozen yet: try again next run
        started = datetime.now(timezone.utc).isoformat()
        payload = json.loads(r[0])
        if source == "journal":
            live_up = payload.get("up")                   # the probability AI #1 froze at the opening
        ff = payload.get("frozen_features") or {}
        values = ff.get("values") or {}
        opens_ts = datetime.fromisoformat(opens).timestamp()
        flow = flow_at(f, opens_ts)
        cands = candidates(values, live_up, flow, models)
        rec = {"ticker": t, "opens_at": opens, "closes_at": closes, "recorded_at": datetime.now(timezone.utc).isoformat(),
               "ai1_recorded_p_up": live_up, "ai1_source": source, "candidates": cands, "lock_version": LOCK_VERSION,
               "timing": {"inference_started_at": started, "ai1_generated_at": payload.get("generated_at"),
                          "ai1_input_cutoff": payload.get("input_data_cutoff"),
                          "ai1_max_input_received_at": ff.get("max_input_received_at"),
                          "ai1_frozen_status": ff.get("status"), "flow_cutoff": opens,
                          "flow_last_row_at": last_flow_rows(f, opens_ts)}}
        with locks.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
            fh.flush(); os.fsync(fh.fileno())
        written += 1
    return written


PRESTART_S = 90


def target_quarter(now):
    """The opening to wait for: the next quarter-hour if it is <= PRESTART_S away (start early so the models are
    already loaded at the open), else the current one."""
    q = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    nxt = q + timedelta(minutes=15)
    return nxt if (nxt - now).total_seconds() <= PRESTART_S else q


def watch(seconds, poll=1.0):
    """Lock as soon as the opening record exists: poll until the current quarter's opening is locked or time runs out."""
    deadline, total = time.monotonic() + seconds, 0
    quarter = target_quarter(datetime.now(timezone.utc))
    models = cand2_status.load_models()
    while True:
        total += run(HOME / "sent.sqlite3", ind1_status.JOURNAL, HOME / "orderbook_research.sqlite3", models=models)
        a = sqlite3.connect(f"file:{HOME / 'sent.sqlite3'}?mode=ro", uri=True)
        j = sqlite3.connect(f"file:{ind1_status.JOURNAL}?mode=ro", uri=True, timeout=5)
        now = datetime.now(timezone.utc)
        due = {r[0] for r in due_openings(a, j, quarter.isoformat(), now) if r[1] >= quarter.isoformat()}             if now >= quarter else set()
        a.close(); j.close()
        if (due and due <= locked_tickers()) or time.monotonic() >= deadline:
            return total
        time.sleep(poll)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", type=float, default=0.0, help="poll up to this many seconds for the current opening")
    args = ap.parse_args()
    n = watch(args.watch) if args.watch > 0 else run(HOME / "sent.sqlite3", ind1_status.JOURNAL, HOME / "orderbook_research.sqlite3")
    print(json.dumps({"locked": n}))
