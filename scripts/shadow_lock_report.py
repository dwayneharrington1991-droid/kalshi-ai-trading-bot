"""Prospective report from shadow locks only (research). Writes ~/dual-ai-alerts/shadow_lock_report.json.

Each first lock per market is classified from its timestamps (lines are never rewritten or relabelled):
  OPENING_LIVE    inference locked within OPENING_WINDOW_S of the open, every input cutoff at/before the open
  DELAYED_FROZEN  inputs frozen at/before the open, but locked later (still before the close)
  LATE            recorded at/after the close (never counted)
  INVALID_TIMING  an input cutoff after the open, or a required timestamp missing/unparseable
Only OPENING_LIVE counts toward prospective opening accuracy; DELAYED_FROZEN is reported separately.
Retrospective reconstructions never enter the lock file and are never counted here.

Probabilities must be finite real numbers in [0, 1]; anything else is excluded from paired metrics and counted as
invalid (separately from missing). Nothing is replaced with 0.5.

Kalshi benchmark (evaluation only, never a model input): the last recorded opening quote observed at or before AI #1's
opening call (generated_at), at most KALSHI_MAX_AGE_S old, with 0 <= bid <= ask <= 1; P(UP) = UP mid.
"""
import json
import math
import os
import sqlite3
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fx1_status import paired_ci  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"
LOCKS = HOME / "shadow_locks.jsonl"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
MODE = "PUBLIC MARKET DATA"
CANDIDATES = ("IND1", "CAL1", "GBX1")
OPENING_WINDOW_S = 30.0
KALSHI_MAX_AGE_S = 5.0
THRESHOLD = 0.55
LOGLOSS_EPS = 1e-6
CLASSES = ("OPENING_LIVE", "DELAYED_FROZEN", "LATE", "INVALID_TIMING")


def valid_p(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0.0 <= x <= 1.0


def _ts(x):
    try:
        d = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return d if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def metrics(ps, ys, threshold=THRESHOLD):
    n = len(ys)
    if not n:
        return {"n": 0}
    calls = [(p, y) for p, y in zip(ps, ys) if p >= threshold or p <= 1 - threshold]
    right = sum(1 for p, y in calls if (p >= .5) == (y == 1))
    ll = -sum(y * math.log(min(max(p, LOGLOSS_EPS), 1 - LOGLOSS_EPS)) +
              (1 - y) * math.log(1 - min(max(p, LOGLOSS_EPS), 1 - LOGLOSS_EPS)) for p, y in zip(ps, ys)) / n
    return {"n": n, "brier": sum((p - y) ** 2 for p, y in zip(ps, ys)) / n, "log_loss": ll,
            "calls": len(calls), "right": right, "wrong": len(calls) - right,
            "accuracy": right / len(calls) if calls else None, "coverage": len(calls) / n}


def valid_locks(path=LOCKS):
    """First lock per ticker, kept only if recorded strictly before the market's close (back-compatible helper)."""
    out, late = [], 0
    for r in first_locks(path):
        rec, close = _ts(r.get("recorded_at")), _ts(r.get("closes_at"))
        if rec is None or close is None or rec >= close:
            late += 1
            continue
        out.append(r)
    return out, late


def first_locks(path=LOCKS):
    seen, out = set(), []
    for line in (path.read_text().splitlines() if path.exists() else []):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("ticker") in seen:
            continue
        seen.add(r.get("ticker"))
        out.append(r)
    return out


def classify(lock, journal_meta=None):
    """Timing class of one lock. journal_meta supplies AI #1 timestamps for v1 locks that predate the timing fields."""
    timing = dict(journal_meta or {})
    timing.update({k: v for k, v in (lock.get("timing") or {}).items() if v is not None})
    opens, close, rec = _ts(lock.get("opens_at")), _ts(lock.get("closes_at")), _ts(lock.get("recorded_at"))
    if opens is None or close is None or rec is None:
        return "INVALID_TIMING"
    if rec >= close:
        return "LATE"
    cutoff = _ts(timing.get("ai1_input_cutoff"))
    if cutoff is None or cutoff > opens:
        return "INVALID_TIMING"
    for v in (timing.get("flow_last_row_at") or {}).values():   # v1 locks: flow_at enforces ts <= open in code
        if v is not None and (_ts(v) is None or _ts(v) > opens):
            return "INVALID_TIMING"
    return "OPENING_LIVE" if (rec - opens).total_seconds() <= OPENING_WINDOW_S else "DELAYED_FROZEN"


def kalshi_at(quotes, cutoff, max_age_s=KALSHI_MAX_AGE_S):
    """quotes: iterable of (observed_at, up_bid, up_ask). Returns (status, p_up, age_s) for the last quote at/before cutoff."""
    c = _ts(cutoff)
    if c is None:
        return "NO_CUTOFF", None, None
    best = None
    for obs, bid, ask in quotes:
        o = _ts(obs)
        if o is not None and o <= c and (best is None or o > best[0]):
            best = (o, bid, ask)
    if best is None:
        return "MISSING", None, None
    age = (c - best[0]).total_seconds()
    o, bid, ask = best
    if not (valid_p(bid) and valid_p(ask) and bid <= ask):
        return "MALFORMED", None, age
    if age > max_age_s:
        return "STALE", None, age
    return "OK", (bid + ask) / 2, age


def journal_meta(j, ticker):
    r = j.execute("SELECT payload FROM btc_engine_opening WHERE mode=? AND ticker=?", (MODE, ticker)).fetchone()
    if not r:
        return {}
    p = json.loads(r[0])
    return {"ai1_generated_at": p.get("generated_at"), "ai1_input_cutoff": p.get("input_data_cutoff")}


def journal_quotes(j, ticker):
    return j.execute("SELECT observed_at, up_bid, up_ask FROM opening_quote_snapshots WHERE mode=? AND ticker=?",
                     (MODE, ticker)).fetchall()


def score_class(rows, outcome, kalshi):
    """rows: settled locks of one timing class. kalshi: ticker -> (status, p, age)."""
    res = {"settled": len(rows), "ai1_invalid": 0, "ai1_missing": 0, "candidates": {}}
    k_status = [kalshi.get(r["ticker"], ("NOT_LOOKED_UP", None, None)) for r in rows]
    ages = [a for s, _, a in k_status if s == "OK"]
    res["kalshi"] = {"coverage": sum(1 for s, _, _ in k_status if s == "OK"),
                     "status_counts": {s: sum(1 for x in k_status if x[0] == s) for s in sorted({x[0] for x in k_status})},
                     "freshness_s_median": statistics.median(ages) if ages else None, "freshness_s_max": max(ages) if ages else None}
    for name in CANDIDATES:
        paired, invalid, missing = [], 0, 0
        for r in rows:
            ai1, c = r.get("ai1_recorded_p_up"), (r.get("candidates") or {}).get(name, {}).get("p_up")
            if c is None:
                missing += 1
                continue
            if not valid_p(c):
                invalid += 1
                continue
            if not valid_p(ai1):
                continue
            paired.append((r["ticker"], ai1, c, 1 if outcome[r["ticker"]] == "UP" else 0))
        out = {"n": len(paired), "invalid": invalid, "missing": missing}
        if paired:
            _, a1, cd, y = map(list, zip(*paired))
            out.update(candidate=metrics(cd, y), ai1_same_markets=metrics(a1, y),
                       brier_candidate_minus_ai1_ci95=paired_ci(a1, cd, y))
            kp = [(kalshi[t][1], c, yy) for t, _, c, yy in paired if kalshi.get(t, ("",))[0] == "OK"]
            if kp:
                kk, kc, ky = map(list, zip(*kp))
                out["kalshi_benchmark"] = {"paired_n": len(kp), "kalshi": metrics(kk, ky), "candidate": metrics(kc, ky),
                                           "brier_candidate_minus_kalshi_ci95": paired_ci(kk, kc, ky)}
            else:
                out["kalshi_benchmark"] = {"paired_n": 0}
        res["candidates"][name] = out
    for r in rows:
        ai1 = r.get("ai1_recorded_p_up")
        if ai1 is None:
            res["ai1_missing"] += 1
        elif not valid_p(ai1):
            res["ai1_invalid"] += 1
    return res


def report(alerts, journal=JOURNAL, locks_path=LOCKS):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    outcome = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    j.execute("PRAGMA query_only = 1")
    locks = first_locks(locks_path)
    by_class, kalshi = {c: [] for c in CLASSES}, {}
    for r in locks:
        meta = journal_meta(j, r.get("ticker")) if not (r.get("timing") or {}).get("ai1_input_cutoff") else {}
        cls = classify(r, meta)
        by_class[cls].append(r)
        if cls in ("OPENING_LIVE", "DELAYED_FROZEN") and r.get("ticker") in outcome:
            cutoff = (r.get("timing") or {}).get("ai1_generated_at") or meta.get("ai1_generated_at") \
                or journal_meta(j, r["ticker"]).get("ai1_generated_at")
            kalshi[r["ticker"]] = kalshi_at(journal_quotes(j, r["ticker"]), cutoff)
    res = {"opening_window_s": OPENING_WINDOW_S, "kalshi_max_age_s": KALSHI_MAX_AGE_S, "threshold": THRESHOLD,
           "first_locks": len(locks), "class_counts": {c: len(v) for c, v in by_class.items()}}
    for cls in ("OPENING_LIVE", "DELAYED_FROZEN"):
        res[cls] = score_class([r for r in by_class[cls] if r.get("ticker") in outcome], outcome, kalshi)
    return res


def main():
    res = {"generated_at": datetime.now(timezone.utc).isoformat(), **report(HOME / "sent.sqlite3"),
           "note": "Only OPENING_LIVE locks count as prospective opening results. Research only; no live call changes."}
    tmp = HOME / "shadow_lock_report.json.tmp"
    tmp.write_text(json.dumps(res, indent=1))
    os.replace(tmp, HOME / "shadow_lock_report.json")
    print(json.dumps({"class_counts": res["class_counts"],
                      "settled": {c: res[c]["settled"] for c in ("OPENING_LIVE", "DELAYED_FROZEN")}}))


if __name__ == "__main__":
    main()
