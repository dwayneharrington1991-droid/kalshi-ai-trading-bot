"""AUTO-TRADE TESTING service - PAPER MODE ONLY (never submits, cancels or modifies a real order; no credentials).

Reads public Kalshi order books (GET /markets/{ticker}/orderbook, unauthenticated), the alert ledger's opening calls
as an UNVALIDATED test signal, and official outcomes; runs src/paper_trading/engine.py; writes an append-only ledger
~/dual-ai-alerts/paper/paper.sqlite3, a state snapshot, and ~/dual-ai-alerts/paper/paper_latest.json for a dashboard
panel. Emergency stop: create ~/dual-ai-alerts/paper/EMERGENCY_STOP. There is no live mode and no switch to one.
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.paper_trading.engine import Config, Engine, Ledger, Position, Quote, summary  # noqa: E402

HOME = Path.home() / "dual-ai-alerts"
DIR = HOME / "paper"
ALERTS = HOME / "sent.sqlite3"
BOOK_URL = "https://api.elections.kalshi.com/trade-api/v2/markets/{}/orderbook?depth=1"
STRATEGY = "UNVALIDATED_TEST: COMBINED CALL at the opening"
FAST_S, SLOW_S = 2.0, 10.0


def parse_book(ticker, data, received_ts, fee_multiplier=1.0):
    """Kalshi returns YES bids and NO bids only; best bid = last (highest) level. Accepts the fixed-point dollar
    format (orderbook_fp.yes_dollars) and the legacy cents format (orderbook.yes)."""
    fp = data.get("orderbook_fp")
    if isinstance(fp, dict):
        yes, no, scale = fp.get("yes_dollars") or [], fp.get("no_dollars") or [], 1.0
    else:
        ob = data.get("orderbook") or {}
        yes, no, scale = ob.get("yes") or [], ob.get("no") or [], 100.0

    def best(levels):
        try:
            p, n = levels[-1]
            return float(p) / scale, float(n)
        except (IndexError, TypeError, ValueError):
            return None, 0.0
    yb, ys = best(yes)
    nb, ns = best(no)
    return Quote(ticker, yb, ys, nb, ns, received_ts, "open", fee_multiplier)


def fetch_quote(ticker, fee_multiplier):
    req = urllib.request.Request(BOOK_URL.format(ticker), headers={"User-Agent": "paper-research-client"})
    with urllib.request.urlopen(req, timeout=4) as r:
        data = json.loads(r.read())
    return parse_book(ticker, data, time.time(), fee_multiplier)


def current_opening(a, now):
    r = a.execute("SELECT ticker, opens_at, closes_at, combined FROM openings WHERE kind='READY' AND opens_at<=? "
                  "ORDER BY opens_at DESC LIMIT 1", (datetime.fromtimestamp(now, timezone.utc).isoformat(),)).fetchone()
    if not r:
        return None
    return {"ticker": r[0], "opens_ts": datetime.fromisoformat(r[1]).timestamp(),
            "closes_ts": datetime.fromisoformat(r[2]).timestamp(), "call": r[3]}


def save_state(e):
    st = {"cash": e.cash, "traded": sorted(e.traded), "realized": e.realized, "halted": e.halted,
          "positions": {t: asdict(p) for t, p in e.positions.items()}, "next_id": e._next_id}
    tmp = DIR / "state.json.tmp"
    tmp.write_text(json.dumps(st))
    os.replace(tmp, DIR / "state.json")


def load_engine(config, ledger):
    path = DIR / "state.json"
    if not path.exists():
        return Engine(config, ledger)
    st = json.loads(path.read_text())
    e = Engine(config, ledger, cash=st["cash"])
    e.traded, e.realized, e.halted, e._next_id = set(st["traded"]), st["realized"], st["halted"], st["next_id"]
    e.positions = {t: Position(**p) for t, p in st["positions"].items()}
    ledger.add(time.time(), "RESTART", cash=e.cash, open_positions=list(e.positions),
               note="pending orders from before the restart are void (never assumed filled)")
    return e


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    config = Config()
    ledger = Ledger(DIR / "paper.sqlite3")
    e = load_engine(config, ledger)
    last_quote, last_err = None, None
    while True:
        now = time.time()
        a = sqlite3.connect(f"file:{ALERTS}?mode=ro", uri=True, timeout=5)
        try:
            op = current_opening(a, now)
            outcomes = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
        finally:
            a.close()
        for t in [t for t in e.positions if t in outcomes]:
            e.on_settlement(now, t, outcomes[t])
        live = op and op["opens_ts"] <= now < op["closes_ts"]
        want = live and (op["ticker"] in e.positions or e.orders or
                         (op["call"] in ("UP", "DOWN") and op["ticker"] not in e.traded
                          and now - op["opens_ts"] <= config.entry_window_s[1]))
        if want:
            try:
                last_quote, last_err = fetch_quote(op["ticker"], 1.0), None
            except Exception as exc:  # noqa: BLE001 - a failed read is recorded; stale quotes block all actions
                last_err = f"{type(exc).__name__}: {exc}"[:160]
            emergency = (DIR / "EMERGENCY_STOP").exists()
            e.on_quote(now, last_quote, emergency=emergency)
            if op["call"] in ("UP", "DOWN") and op["ticker"] not in e.traded and not emergency:
                e.on_signal(now, last_quote, {"ticker": op["ticker"], "side": op["call"], "strategy": STRATEGY,
                                              "opens_ts": op["opens_ts"], "closes_ts": op["closes_ts"]})
        elif e.orders:
            e.on_quote(now, None)
        save_state(e)
        status = {"generated_at": now, "mode": "PAPER", "live_trading": "DISABLED", "strategy": STRATEGY,
                  "config": asdict(config), "cash": round(e.cash, 4), "halted": e.halted, "quote_error": last_err,
                  "open_positions": [asdict(p) | {"unrealized_net": (e.unrealized_net(p, last_quote)
                                     if last_quote and last_quote.ticker == p.ticker else None)} for p in e.positions.values()],
                  "pending_orders": [asdict(o) for o in e.orders.values()],
                  "performance": summary(ledger.events(), config.starting_cash)}
        tmp = DIR / "paper_latest.json.tmp"
        tmp.write_text(json.dumps(status, default=str))
        os.replace(tmp, DIR / "paper_latest.json")
        time.sleep(FAST_S if want or e.orders else SLOW_S)


if __name__ == "__main__":
    main()
