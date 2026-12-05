"""MK1 prospective scorer (research only; nothing is fitted, nothing changes a live call; no trading).

Scores the fixed rules in research_artifacts/mk1/spec.json on markets opening at or after the pre-registered
prospective start, using the locked calls and official outcomes in the alert ledger and the Kalshi quotes stored
at or before each decision. Writes ~/dual-ai-alerts/mk1_status.json atomically.
"""
import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE.parent / "research_artifacts" / "mk1" / "spec.json").read_text())
HOME = Path.home() / "dual-ai-alerts"
JOURNAL = Path.home() / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
MODE = "PUBLIC MARKET DATA"
# The ledger stores "+00:00" ISO strings; compare in that exact format ("Z" would sort after "+" and drop markets).
START = datetime.fromisoformat(SPEC["prospective_start"].replace("Z", "+00:00")).isoformat()
MARGIN, SLIP = 0.08, 0.01
MIN_SIZE = 1.0          # contracts displayed at the ask; MINUTE-6 lock quotes carry no size (reported as a limitation)
QUOTE_SQL = ("SELECT up_ask, down_ask, fee_multiplier, up_ask_size, down_ask_size, up_bid FROM opening_quote_snapshots WHERE mode=? AND ticker=? "
             "AND observed_at<=? ORDER BY observed_at DESC LIMIT 1")


def fee(p, m=1.0):
    return math.ceil(0.07 * (m or 1.0) * p * (1 - p) * 100 - 1e-12) / 100


def europe(opens_at):
    return 8 <= int(opens_at[11:13]) < 14


def edge_call(p, up_ask, down_ask, m):
    up_cost, dn_cost = up_ask + fee(up_ask, m), down_ask + fee(down_ask, m)
    if p - up_cost >= MARGIN:
        return "UP", up_ask
    if (1 - p) - dn_cost >= MARGIN:
        return "DOWN", down_ask
    return None, None


def summarise(trades):
    """trades: list of (direction, ask, fee_mult, outcome)."""
    pnl = [(1.0 if d == y else 0.0) - a - fee(a, m) - SLIP for d, a, m, y in trades]
    n = len(pnl)
    right = sum(1 for d, a, m, y in trades if d == y)
    out = {"trades": n, "right": right, "accuracy": right / n if n else None,
           "net_per_contract": sum(pnl) / n if n else None, "net_ci95": None}
    if n >= 2:
        mu = sum(pnl) / n
        sd = (sum((x - mu) ** 2 for x in pnl) / (n - 1)) ** .5
        out["net_ci95"] = [mu - 1.96 * sd / n ** .5, mu + 1.96 * sd / n ** .5]
    out["shows_value"] = bool(n >= SPEC["decision_after"]["min_trades_per_rule"] and out["net_ci95"]
                              and out["net_ci95"][0] > 0)
    return out


def score(alerts, journal):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True)
    j = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    j.execute("PRAGMA query_only = 1")
    if any(r[-1].startswith("SCAN") for r in j.execute("EXPLAIN QUERY PLAN " + QUOTE_SQL, (MODE, "x", "y"))):
        raise SystemExit("refused: quote lookup is not indexed")
    out = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    rules = {k: [] for k in SPEC["rules"]}
    unfillable = {k: 0 for k in SPEC["rules"]}
    calib = {"combined": [], "ai2": [], "kalshi_mid": []}
    markets = 0
    for t, opens, gen, comb, comb_p, ch_p in a.execute(
            "SELECT ticker, opens_at, generated_at, combined, combined_up, challenger_up FROM openings "
            "WHERE kind='READY' AND opens_at>=? ORDER BY opens_at", (START,)):
        if t not in out:
            continue
        markets += 1
        q = j.execute(QUOTE_SQL, (MODE, t, gen)).fetchone()
        if not q or None in q[:2]:
            continue
        ua, da, m, us, ds, ub = q
        y = 1.0 if out[t] == "UP" else 0.0
        if isinstance(comb_p, (int, float)) and isinstance(ch_p, (int, float)) and ub is not None:
            calib["combined"].append((comb_p, y)); calib["ai2"].append((ch_p, y)); calib["kalshi_mid"].append(((ub + ua) / 2, y))

        def add(key, d, ask):
            size = us if d == "UP" else ds
            if size is None or size < MIN_SIZE:            # displayed ask too thin to fill one contract
                unfillable[key] += 1
            else:
                rules[key].append((d, ask, m, out[t]))
        if comb in ("UP", "DOWN"):
            ask = ua if comb == "UP" else da
            add("baseline_combined", comb, ask)
            if not europe(opens):
                add("H2_combined_skip_europe", comb, ask)
        for key, p in (("H1_combined_edge_08", comb_p), ("H1_ai2_edge_08", ch_p)):
            if isinstance(p, (int, float)):
                d, ask = edge_call(p, ua, da, m)
                if d:
                    add(key, d, ask)
    for t, opens, d, ua, da in a.execute("SELECT ticker, opens_at, direction, up_ask, down_ask FROM minute6 "
                                         "WHERE opens_at>=? ORDER BY opens_at", (START,)):
        if t not in out or d not in ("UP", "DOWN") or ua is None or da is None:
            continue
        ask = ua if d == "UP" else da
        rules["baseline_minute6"].append((d, ask, 1.0, out[t]))
        if ask >= 0.50:
            rules["H3_minute6_defer_to_market"].append((d, ask, 1.0, out[t]))
    results = {k: {**summarise(v), "unfillable_thin_ask": unfillable[k]} for k, v in rules.items()}
    results["_calibration_brier"] = {k: (sum((p - yy) ** 2 for p, yy in v) / len(v) if v else None, len(v))
                                     for k, v in calib.items()}
    return markets, results


def main():
    now = datetime.now(timezone.utc)
    markets, results = score(HOME / "sent.sqlite3", JOURNAL)
    status = {"generated_at": now.isoformat(), "test": SPEC["name"], "prospective_start": START,
              "settled_markets": markets, "rules": results,
              "status": "COLLECTING DATA" if now.isoformat() < SPEC["decision_after"]["or_by"] else "DECISION DUE",
              "note": "Research only. Costs include ask, fee and 1c slippage. No live call changes; no trading."}
    tmp = HOME / "mk1_status.json.tmp"
    tmp.write_text(json.dumps(status, indent=1))
    os.replace(tmp, HOME / "mk1_status.json")
    print(json.dumps({k: (v["trades"], v["accuracy"] and round(v["accuracy"], 3)) for k, v in results.items()
                      if not k.startswith("_")}))


if __name__ == "__main__":
    main()
