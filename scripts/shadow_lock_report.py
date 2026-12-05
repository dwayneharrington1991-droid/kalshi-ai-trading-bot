"""Prospective report from shadow locks only (research). Writes ~/dual-ai-alerts/shadow_lock_report.json.

Each first lock per market is classified from its timestamps (lines are never rewritten or relabelled):
  OPENING_LIVE    inference locked within OPENING_WINDOW_S of the open, every input cutoff at/before the open
  DELAYED_FROZEN  inputs frozen at/before the open, but locked later (still before the close)
  LATE            recorded at/after the close (never counted)
  INVALID_TIMING  an input cutoff after the open, or a required timestamp missing/unparseable
OPENING_LIVE describes the registered 30-second LOCK2 convention. The stricter proven_at_open result requires
inference and original receipt evidence and immutable publication by the market opening.
Retrospective reconstructions never enter the lock file and are never counted here.

Probabilities must be finite real numbers in [0, 1]; anything else is excluded from paired metrics and counted as
invalid (separately from missing). Nothing is replaced with 0.5.

Kalshi benchmark (evaluation only, never a model input): the last recorded opening quote observed at or before AI #1's
opening call (generated_at), at most KALSHI_MAX_AGE_S old, with 0 <= bid <= ask <= 1 and original event,
receipt and persistence clocks in order at or before that call. P(UP) is the YES mid.
"""
import argparse
import json
import math
import os
import statistics
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fx1_status import paired_ci  # noqa: E402
from opening_research_evidence import classify_opening, diagnostics, official_settlements, probability, reader  # noqa: E402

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
    return probability(x)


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
    calls = [(p, y) for p, y in zip(ps, ys) if p >= threshold or p <= round(1 - threshold, 15)]
    right = sum(1 for p, y in calls if (p >= .5) == (y == 1))
    ll = -sum(y * math.log(min(max(p, LOGLOSS_EPS), 1 - LOGLOSS_EPS)) +
              (1 - y) * math.log(1 - min(max(p, LOGLOSS_EPS), 1 - LOGLOSS_EPS)) for p, y in zip(ps, ys)) / n
    return {"n": n, "brier": sum((p - y) ** 2 for p, y in zip(ps, ys)) / n, "log_loss": ll,
            "calls": len(calls), "right": right, "wrong": len(calls) - right,
            "accuracy": right / len(calls) if calls else None, "coverage": len(calls) / n,
            "calibration": diagnostics(ps, ys)["calibration"]}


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
    supplied = lock.get("timing")
    if supplied is not None and not isinstance(supplied, dict):
        return "INVALID_TIMING"
    timing.update({k: v for k, v in (supplied or {}).items() if v is not None})
    opens, close, rec = _ts(lock.get("opens_at")), _ts(lock.get("closes_at")), _ts(lock.get("recorded_at"))
    if opens is None or close is None or rec is None:
        return "INVALID_TIMING"
    if rec < opens or close != opens + timedelta(minutes=15):
        return "INVALID_TIMING"
    if rec >= close:
        return "LATE"
    cutoff = _ts(timing.get("ai1_input_cutoff"))
    if cutoff is None or cutoff > opens:
        return "INVALID_TIMING"
    for field, upper in (("inference_started_at", rec), ("ai1_generated_at", rec),
                         ("ai1_max_input_received_at", opens), ("flow_cutoff", opens)):
        # max input receipt is bounded by the OPENING (AI #1's data_cutoff); input_data_cutoff is only the
        # reference-price receipt and other sources may legitimately arrive after it, still before the open.
        if timing.get(field) is not None:
            stamp = _ts(timing[field])
            if stamp is None or stamp > upper:
                return "INVALID_TIMING"
    flow = timing.get("flow_last_row_at")
    if flow is not None and not isinstance(flow, dict):
        return "INVALID_TIMING"
    for v in (flow or {}).values():   # v1 locks: flow_at enforces ts <= open in code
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


def journal_quotes(j, ticker, opens, cutoff, require_exchange_clock=True):
    """Only archived quotes with original receipt and persistence clocks in order at/before the cutoff. The strict tier
    also requires Kalshi's own event clock; the journal never records one for opening snapshots (REST order book), so
    the receipt-timed tier (event clock absent, receipt == observation <= persistence <= cutoff) is reported apart."""
    bound, opening = _ts(cutoff), _ts(opens)
    if bound is None or opening is None:
        return
    start = bound - timedelta(seconds=KALSHI_MAX_AGE_S)
    for obs, opened, event, bid, ask, payload in j.execute(
            "SELECT observed_at,opens_at,quote_event_time,up_bid,up_ask,payload FROM opening_quote_snapshots "
            "WHERE mode=? AND ticker=? AND observed_at>=? AND observed_at<=?",
            (MODE, ticker, start.astimezone(timezone.utc).isoformat(), bound.astimezone(timezone.utc).isoformat())):
        observed, exchange = _ts(obs), _ts(event)
        try:
            evidence = json.loads(payload)
            receipt, persisted = _ts(evidence["received_at"]), _ts(evidence["recorded_at"])
        except (TypeError, ValueError, KeyError):
            continue
        if exchange is None and not require_exchange_clock:
            exchange = observed
        if (_ts(opened) == opening and receipt == observed and None not in (exchange, observed, persisted)
                and start <= exchange <= observed <= persisted <= bound
                and valid_p(bid) and valid_p(ask) and bid <= ask):
            yield obs, bid, ask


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
            ai1, members = r.get("ai1_recorded_p_up"), r.get("candidates")
            if members is not None and not isinstance(members, dict):
                invalid += 1
                continue
            member = (members or {}).get(name)
            if member is not None and not isinstance(member, dict):
                invalid += 1
                continue
            c = (member or {}).get("p_up")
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


def report(alerts, journal=JOURNAL, locks_path=LOCKS, window=None):
    with closing(reader(alerts)) as a:
        verified = official_settlements(a)
    if window is not None:
        start, end = window
        if start >= end:
            raise ValueError("start must precede end")
        verified = {t: row for t, row in verified.items() if start <= row[0] < end}
    with closing(reader(journal)) as j:
        return _report(j, verified, locks_path, window)


def _report(j, verified, locks_path, window):
    outcome = {t: row[1] for t, row in verified.items()}
    locks = first_locks(locks_path)
    by_class, kalshi, kalshi_rt = {c: [] for c in CLASSES}, {}, {}
    strict = Counter()
    exact = []
    seen_scoped = set()
    for r in locks:
        ticker = r.get("ticker")
        timing = r["timing"] if isinstance(r.get("timing"), dict) else {}
        meta = journal_meta(j, ticker) if not timing.get("ai1_input_cutoff") else {}
        if window is not None and ticker not in outcome:
            continue
        cls = classify(r, meta)
        if ticker in verified:
            opening = verified[ticker][0]
            close = opening + timedelta(minutes=15)
            if (_ts(r.get("opens_at")), _ts(r.get("closes_at"))) != (opening, close):
                cls = "INVALID_TIMING"
            else:
                # Inference start is a lower bound. The immutable publication is
                # the upper bound on when the result itself was available.
                clock = classify_opening(dict(r, inferred_at=timing.get("inference_started_at"),
                                              latest_feature_received_at=timing.get("ai1_max_input_received_at")),
                                         opening, close)
                if clock == "OPENING_PROSPECTIVE" and cls != "OPENING_LIVE":
                    clock = "UNVERIFIED"
                if clock == "OPENING_PROSPECTIVE":
                    members = r.get("candidates")
                    gbx = members.get("GBX1", {}) if isinstance(members, dict) else {}
                    flow = timing.get("flow_last_row_at") or {}
                    if (isinstance(gbx, dict) and valid_p(gbx.get("p_up"))
                            and not all(_ts(flow.get(venue)) is not None for venue in ("coinbase", "kraken"))):
                        clock = "UNVERIFIED"
                if clock == "OPENING_PROSPECTIVE":
                    exact.append(r)
                if clock == "RETROSPECTIVE" and cls != "LATE":
                    cls = "INVALID_TIMING"
                strict[clock] += 1
                seen_scoped.add(ticker)
        by_class[cls].append(r)
        if cls in ("OPENING_LIVE", "DELAYED_FROZEN") and ticker in outcome:
            cutoff = timing.get("ai1_generated_at") or meta.get("ai1_generated_at") \
                or journal_meta(j, ticker).get("ai1_generated_at")
            at, recorded = _ts(cutoff), _ts(r.get("recorded_at"))
            if at is not None and verified[ticker][0] <= at <= recorded:
                kalshi[ticker] = kalshi_at(journal_quotes(j, ticker, r["opens_at"], cutoff), cutoff)
                kalshi_rt[ticker] = kalshi_at(journal_quotes(j, ticker, r["opens_at"], cutoff, False), cutoff)
    res = {"opening_window_s": OPENING_WINDOW_S, "kalshi_max_age_s": KALSHI_MAX_AGE_S, "threshold": THRESHOLD,
           "first_locks": len(locks), "class_counts": {c: len(v) for c, v in by_class.items()},
           "strict_timing_counts": dict(strict), "proven_at_open": score_class(exact, outcome, kalshi),
           "registered_settled_opportunities": len(verified) if window is not None else None,
           "missing_settled_locks": len(verified) - len(seen_scoped) if window is not None else None}
    for cls in ("OPENING_LIVE", "DELAYED_FROZEN"):
        rows = [r for r in by_class[cls] if r.get("ticker") in outcome]
        res[cls] = score_class(rows, outcome, kalshi)
        rt = score_class(rows, outcome, kalshi_rt)
        res[cls]["kalshi_receipt_timed"] = {"kalshi": rt["kalshi"], "candidates": {
            n: v.get("kalshi_benchmark") for n, v in rt["candidates"].items()}}
    return res


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alerts", type=Path, default=HOME / "sent.sqlite3")
    parser.add_argument("--journal", type=Path, default=JOURNAL)
    parser.add_argument("--locks", type=Path, default=LOCKS)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--stdout", action="store_true")
    args = parser.parse_args()
    window = None
    if args.start is not None or args.end is not None:
        window = (_ts(args.start), _ts(args.end))
        if None in window or window[0] >= window[1]:
            parser.error("start and end need UTC offsets and start must precede end")
    res = {"generated_at": datetime.now(timezone.utc).isoformat(),
           **report(args.alerts, args.journal, args.locks, window),
           "note": "OPENING_LIVE uses the LOCK2 30-second convention. Use proven_at_open for strict opening results."}
    if args.stdout:
        print(json.dumps(res, indent=1, allow_nan=False))
        return
    tmp = HOME / "shadow_lock_report.json.tmp"
    tmp.write_text(json.dumps(res, indent=1, allow_nan=False))
    os.replace(tmp, HOME / "shadow_lock_report.json")
    print(json.dumps({"class_counts": res["class_counts"],
                      "settled": {c: res[c]["settled"] for c in ("OPENING_LIVE", "DELAYED_FROZEN")}}))


if __name__ == "__main__":
    main()
