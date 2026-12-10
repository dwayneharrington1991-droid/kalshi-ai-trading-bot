"""Append-only Smart Scalp shadow observations and receipt-time research scoring."""
import math
import sqlite3
from bisect import bisect_left, bisect_right
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import research_scalp as sc

HORIZONS = (120, 180, 240, 300)
DELAYS = (3, 5, 10, 15)
VERSION = "bid-direction-v1"
GRID = 30
QUOTE_TOLERANCE = 4.0
SIGNAL_LIFETIME = 5.0
UNIT_SIZE = 1
TARGET, STOP = 0.03, -0.10
SIDES = ("UP", "DOWN")


@dataclass(frozen=True)
class Quote:
    ts: float
    up: tuple
    down: tuple
    btc: float | None = None
    btc_ts: float | None = None

    def side(self, side):
        return self.up if side == "UP" else self.down


def number(value, minimum, maximum=math.inf):
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        if math.isfinite(value) and minimum <= value <= maximum:
            return float(value)
    return None


def make_quote(ts, row, btc_ts):
    def side(keys):
        ask, ask_size, bid, bid_size = (row.get(key) for key in keys)
        ask, bid = number(ask, 0.0001, .9999), number(bid, 0.0001, .9999)
        ask_size, bid_size = number(ask_size, 0), number(bid_size, 0)
        if ask is not None and bid is not None and ask < bid:
            return (None,) * 4
        return bid, ask, bid_size, ask_size

    btc = number(row.get("ref"), 1) if btc_ts is not None and 0 <= ts - btc_ts <= 5 else None
    return Quote(ts, side(sc.SIDES["UP"]), side(sc.SIDES["DOWN"]), btc, btc_ts if btc is not None else None)


def executable(price, size):
    return price is not None and size is not None and size >= UNIT_SIZE


def direction(change):
    return "UP" if change > 1e-8 else "DOWN" if change < -1e-8 else "FLAT"


def momentum(quotes, times, index, side):
    now = quotes[index]
    before = bisect_right(times, now.ts - 30, hi=index) - 1
    if before < 0 or now.ts - quotes[before].ts > 30 + QUOTE_TOLERANCE:
        return "WAIT"
    current, _, depth, _ = now.side(side)
    previous, _, previous_depth, _ = quotes[before].side(side)
    if not executable(current, depth) or not executable(previous, previous_depth):
        return "WAIT"
    return direction(current - previous)


def btc_momentum(quotes, times, index):
    now = quotes[index]
    idx = bisect_right(times, now.ts - 30, hi=index) - 1
    if idx < 0 or now.ts - times[idx] > 30 + QUOTE_TOLERANCE:
        return None
    before = quotes[idx]
    if (now.btc is None or before.btc is None or now.btc_ts is None or before.btc_ts is None
            or now.btc_ts <= before.btc_ts or now.btc_ts > now.ts or before.btc_ts > before.ts):
        return None
    return direction(now.btc / before.btc - 1)


def net(ask, bid):
    return round(bid - ask - sc.fee(ask, UNIT_SIZE) - sc.fee(bid, UNIT_SIZE), 8)


def path(begin, end, quotes, times, side):
    """Require an observed bid sequence. Missing displayed liquidity is seen, not a fill."""
    start = bisect_left(times, begin)
    finish = bisect_left(times, end, lo=start)
    if finish >= len(times) or times[finish] > end + QUOTE_TOLERANCE:
        return None
    last = begin
    bids = []
    for quote in quotes[start:finish + 1]:
        if quote.ts - last > QUOTE_TOLERANCE:
            return None
        bid, _, depth, _ = quote.side(side)
        if bid is None or depth is None:
            return None
        bids.append(bid if executable(bid, depth) else None)
        last = quote.ts
    return bids


def labels(quotes, times, index, decided, closes, side, horizon, delivery=0, execution=True):
    current = quotes[index]
    bid, ask, bid_size, ask_size = current.side(side)
    due = decided + horizon
    if due >= closes or not executable(bid, bid_size):
        return None
    last = bisect_left(times, due)
    fixed_bid = None
    if last < len(quotes) and times[last] < closes and times[last] <= due + QUOTE_TOLERANCE:
        observed, _, depth, _ = quotes[last].side(side)
        if executable(observed, depth):
            fixed_bid = observed
    paths = {}
    for delay in DELAYS if execution else ():
        arrives = decided + delivery + delay
        entry = bisect_left(times, arrives)
        if (not executable(ask, ask_size) or entry >= len(times) or times[entry] >= due
                or times[entry] > arrives + QUOTE_TOLERANCE):
            paths[delay] = {"filled": None}
            continue
        _, paid, _, size = quotes[entry].side(side)
        if paid is None or size is None:
            paths[delay] = {"filled": None}
        elif not executable(paid, size) or paid > ask + 1e-8:
            paths[delay] = {"filled": False}
        else:
            bids = (path(times[entry], due, quotes, times, side)
                    if last < len(times) and times[last] < closes else None)
            if bids is None:
                paths[delay] = {"filled": True, "exit": "UNVERIFIED"}
                continue
            hit = next(((i, net(paid, b)) for i, b in enumerate(bids[:-1])
                        if b is not None and (net(paid, b) >= TARGET or net(paid, b) <= STOP)), None)
            if hit is not None:
                exit_time = times[entry + hit[0]] + delay
                action = bisect_left(times, exit_time, lo=entry + hit[0])
                if (action > last or times[action] > exit_time + QUOTE_TOLERANCE):
                    paths[delay] = {"filled": True, "exit": "MISSED"}
                    continue
                exit_bid = bids[action - entry]
                result = net(paid, exit_bid) if exit_bid is not None else None
                reason = "TARGET" if hit[1] >= TARGET else "STOP"
            else:
                result = net(paid, bids[-1]) if bids[-1] is not None else None
                reason = "DEADLINE"
            paths[delay] = {"filled": True, "exit": reason if result is not None else "MISSED",
                            "net": result, "target": bool(reason == "TARGET" and result is not None
                                                         and result >= TARGET)}
    return {"actual": direction(fixed_bid - bid) if fixed_bid is not None else None,
            "bid": fixed_bid, "paths": paths}


class HorizonJournal:
    def __init__(self, path):
        self.path = Path(path)
        self.db = sqlite3.connect(self.path, timeout=.2)
        try:   # WAL: read-only reporting connections never block quote inserts
            self.db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS horizon_market(ticker TEXT PRIMARY KEY, opens REAL, closes REAL);
            CREATE TABLE IF NOT EXISTS horizon_quote(
                ticker TEXT, receipt REAL, ub REAL, ua REAL, ubs REAL, uas REAL,
                db REAL, da REAL, dbs REAL, das REAL, btc REAL, btc_ts REAL, PRIMARY KEY(ticker,receipt)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS horizon_decision(
                ticker TEXT, slot INTEGER, version TEXT, decided REAL, receipt REAL,
                up TEXT, down TEXT, PRIMARY KEY(ticker,slot,version)) WITHOUT ROWID;
        """)
        for table in ("horizon_market", "horizon_quote", "horizon_decision"):
            for action in ("UPDATE", "DELETE"):
                self.db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} "
                                f"BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'append-only'); END")
        self.db.execute("PRAGMA recursive_triggers=ON")
        self.ticker, self.decision, self.quotes, self.times = None, None, [], []

    def observe(self, market, ts, receipt, row, *, btc_ts=None):
        opens, closes, ticker = market["opens"], market["closes"], market["ticker"]
        if (closes - opens != 900 or not opens <= receipt <= ts < closes
                or ts - receipt > QUOTE_TOLERANCE):
            return
        if ticker != self.ticker:
            stored = self.db.execute("SELECT opens,closes FROM horizon_market WHERE ticker=?", (ticker,)).fetchone()
            if stored and stored != (opens, closes):
                return
            self.quotes, self.times = load_quotes(self.db, ticker)
            self.decision = self.db.execute("SELECT slot,decided,receipt,up,down FROM horizon_decision "
                                            "WHERE ticker=? AND version=? ORDER BY slot DESC LIMIT 1",
                                            (ticker, VERSION)).fetchone()
            self.ticker = ticker
        if self.times and receipt <= self.times[-1]:
            return
        quote = make_quote(receipt, row, btc_ts)
        slot = int((ts - opens) // GRID)
        decision = self.decision
        with self.db:
            if not self.times:
                self.db.execute("INSERT OR IGNORE INTO horizon_market VALUES(?,?,?)", (ticker, opens, closes))
            self.db.execute("INSERT INTO horizon_quote VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (ticker, receipt, *quote.up, *quote.down, quote.btc, quote.btc_ts))
            if decision is None or slot > decision[0]:
                quotes, times = [*self.quotes, quote], [*self.times, receipt]
                pred = [momentum(quotes, times, len(times) - 1, side) for side in SIDES]
                self.db.execute("INSERT INTO horizon_decision VALUES(?,?,?,?,?,?,?)",
                                (ticker, slot, VERSION, ts, receipt, *pred))
                decision = (slot, ts, receipt, *pred)
        self.decision = decision
        self.quotes.append(quote)
        self.times.append(receipt)
        return self.view(market, ts)

    def view(self, market, now):
        quote = self.quotes[-1]
        _, decided, decision_receipt, *predictions = self.decision
        contracts = {}
        for side, prediction in zip(SIDES, predictions):
            bid, ask, size, ask_size = quote.side(side)
            market_close = market["closes"]
            forecasts = {}
            for horizon in HORIZONS:
                expires = min(decided + GRID, market_close - horizon)
                supported = now < expires
                forecasts[horizon] = {
                    "direction": "WAIT", "shadow_momentum": prediction if supported else None,
                    "bid_direction": {"UP": "RISE", "DOWN": "FALL"}.get(prediction, "WAIT") if supported else "WAIT",
                    "prediction_at": decided, "prediction_expires_at": expires if expires > decided else None,
                    "target_at": decided + horizon if expires > decided else None,
                    "future_bid": None, "p_increase": None, "p_decrease": None,
                    "p_target_before_stop": None, "expected_net": None,
                    "reason": "Horizon reaches market close" if now >= market_close - horizon else
                    "Prediction expired" if not supported else "Awaiting independently validated estimates",
                }
            contracts[side] = {"bid": bid if executable(bid, size) else None,
                               "ask": ask if executable(ask, ask_size) else None,
                               "ask_size": ask_size, "bid_size": size, "forecasts": forecasts}
        expiry = min(market["closes"], quote.ts + SIGNAL_LIFETIME)
        return {"version": VERSION, "ticker": market["ticker"], "mode": "PAPER / SHADOW",
                "primary_call": "WAIT", "best_opportunity": None,
                "calls": {h: "WAIT" for h in HORIZONS}, "reason": "No validated 2–5-minute model",
                "prediction_at": decided, "prediction_quote_received_at": decision_receipt,
                "quote_received_at": quote.ts, "closes_at": market["closes"], "quote_expires_at": expiry,
                "signal_expires_at": None, "estimated_net": None, "contracts": contracts}


def load_quotes(db, ticker):
    quotes = [Quote(r[0], tuple(r[1:5]), tuple(r[5:9]), r[9], r[10]) for r in db.execute(
        "SELECT receipt,ub,ua,ubs,uas,db,da,dbs,das,btc,btc_ts FROM horizon_quote WHERE ticker=? ORDER BY receipt", (ticker,))]
    return quotes, [q.ts for q in quotes]


def samples(db, start, end, delivery=0, *, execution=True):
    for ticker, _, closes in db.execute("SELECT ticker,opens,closes FROM horizon_market "
                                       "WHERE opens>=? AND closes<=? ORDER BY opens,ticker", (start, end)):
        quotes, times = load_quotes(db, ticker)
        for decided, receipt, up, down in db.execute(
            "SELECT decided,receipt,up,down FROM horizon_decision WHERE ticker=? AND version=? ORDER BY slot",
            (ticker, VERSION),
        ):
            idx = bisect_left(times, receipt)
            valid = idx < len(times) and times[idx] == receipt and 0 <= decided - receipt <= QUOTE_TOLERANCE
            for side, pred in zip(SIDES, (up, down)):
                for h in HORIZONS:
                    if decided + h < closes:
                        if valid:
                            yield ticker, side, h, pred, quotes[idx].side(side), btc_momentum(quotes, times, idx), labels(
                                quotes, times, idx, decided, closes, side, h, delivery, execution)
                        else:
                            yield ticker, side, h, pred, (None,) * 4, None, None


def scoreboard(db, start, end):
    totals = {h: dict(eligible=0, correct=0, wrong=0, wait=0, invalid=0, flat=0, unchanged_bid=0) for h in HORIZONS}
    for _, _, h, pred, _, _, result in samples(db, start, end, execution=False):
        t = totals[h]
        t["eligible"] += 1
        actual = result["actual"] if result else None
        if actual is None or pred not in ("UP", "DOWN", "WAIT", "FLAT"):
            t["invalid"] += 1
        elif pred == "WAIT":
            t["wait"] += 1
        elif pred == "FLAT":
            t["flat"] += 1
        elif pred == actual:
            t["correct"] += 1
        else:
            t["wrong"] += 1
        t["unchanged_bid"] += actual == "FLAT"
    for t in totals.values():
        calls = t["correct"] + t["wrong"]
        t["accuracy"] = t["correct"] / calls if calls else None
        valid = t["eligible"] - t["invalid"]
        t["coverage"] = calls / valid if valid else None
    return totals


def open_readonly(path):
    return closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True))
