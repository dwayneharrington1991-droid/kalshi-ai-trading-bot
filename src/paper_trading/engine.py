"""Paper-trading engine for KXBTC15M (SIMULATION ONLY - never submits, cancels or modifies a real order).

Pure state machine: feed it fresh quotes, signals, outcomes and the clock; it decides simulated orders, confirms fills
only against a LATER quote, and appends every event to an immutable ledger. No network or order code lives here.

Execution model (deliberately conservative):
  * Taker IOC orders at the best displayed price only. YES ask = 1 - best NO bid (Kalshi returns bids only).
  * An order placed on quote q fills only on the first FRESH quote received at least latency_s later, if that quote is
    still at or better than the limit; quantity = min(remaining, displayed size at that best level). Any remainder is
    cancelled (partial fill). No fresh quote before order_timeout_s -> MISSED. Nothing is assumed filled.
  * Fees: Kalshi quadratic taker fee ceil(0.07 * multiplier * qty * p * (1 - p)) to the cent, on entry and exit.
    Settlement at expiry pays $1/$0 per contract with no fee.
"""
import json
import math
import sqlite3
import time
from dataclasses import asdict, dataclass, field

FEE_RATE = 0.07


def fee(price, qty, multiplier=1.0):
    return math.ceil(FEE_RATE * multiplier * qty * price * (1 - price) * 100 - 1e-9) / 100 if qty > 0 else 0.0


@dataclass(frozen=True)
class Config:
    max_entry_cost: float = 2.00          # per position, contracts x price + entry fee
    max_open_positions: int = 1           # open positions + pending entries
    profit_target_net: float = 0.10       # $ after entry and exit fees
    loss_limit_net: float = 0.60          # $ after fees; exit when unrealised net <= -this
    max_hold_s: float = 600.0
    exit_before_close_s: float = 60.0     # stop trading this close to the close; hold to settlement after
    entry_window_s: tuple = (0.0, 120.0)  # seconds after the open in which a new entry may be placed
    max_entry_price: float = 0.85
    min_entry_price: float = 0.15
    stale_s: float = 5.0
    latency_s: float = 0.5
    order_timeout_s: float = 10.0
    daily_loss_cap: float = 4.00          # realised $ loss per UTC day that halts new entries
    starting_cash: float = 20.00


@dataclass
class Quote:
    ticker: str
    yes_bid: float | None
    yes_bid_size: float
    no_bid: float | None
    no_bid_size: float
    received_ts: float
    status: str = "open"
    fee_multiplier: float = 1.0

    def ask(self, side):          # side "UP" = YES, "DOWN" = NO
        opp = self.no_bid if side == "UP" else self.yes_bid
        size = self.no_bid_size if side == "UP" else self.yes_bid_size
        return (round(1 - opp, 4), size) if opp is not None else (None, 0.0)

    def bid(self, side):
        b = self.yes_bid if side == "UP" else self.no_bid
        size = self.yes_bid_size if side == "UP" else self.no_bid_size
        return (b, size) if b is not None else (None, 0.0)

    def valid(self):
        prices = [p for p in (self.yes_bid, self.no_bid) if p is not None]
        return (self.status == "open" and all(0 < p < 1 for p in prices)
                and (self.yes_bid is None or self.no_bid is None or self.yes_bid + self.no_bid < 1))


@dataclass
class Order:
    id: int
    ticker: str
    side: str
    action: str                   # BUY | SELL
    qty: int
    limit: float
    placed_ts: float
    reason: str


@dataclass
class Position:
    ticker: str
    side: str
    qty: int
    entry_cost: float             # contracts x price + entry fees (cumulative)
    opened_ts: float
    opens_ts: float
    closes_ts: float
    strategy: str
    exit_proceeds: float = 0.0    # net of exit fees, for partially closed quantity
    closed_qty: int = 0


class Ledger:
    """Append-only event log (UPDATE/DELETE refused by triggers)."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS paper_events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, ticker TEXT, side TEXT,
              qty REAL, price REAL, fee REAL, cash REAL, detail TEXT);
            CREATE TRIGGER IF NOT EXISTS paper_events_no_update BEFORE UPDATE ON paper_events
              BEGIN SELECT RAISE(ABORT, 'paper ledger is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS paper_events_no_delete BEFORE DELETE ON paper_events
              BEGIN SELECT RAISE(ABORT, 'paper ledger is append-only'); END;
        """)

    def add(self, ts, kind, ticker=None, side=None, qty=None, price=None, fee_=None, cash=None, **detail):
        deadline = time.monotonic() + 30
        while True:
            try:
                self.db.execute(
                    "INSERT INTO paper_events(ts,kind,ticker,side,qty,price,fee,cash,detail) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (ts, kind, ticker, side, qty, price, fee_, cash, json.dumps(detail, default=str)),
                )
                self.db.commit()
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                self.db.rollback()
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.05)

    def events(self):
        return self.db.execute("SELECT ts,kind,ticker,side,qty,price,fee,cash,detail FROM paper_events ORDER BY id").fetchall()


@dataclass
class Engine:
    config: Config
    ledger: Ledger
    cash: float = None
    positions: dict = field(default_factory=dict)      # ticker -> Position
    orders: dict = field(default_factory=dict)         # id -> Order
    traded: set = field(default_factory=set)           # tickers ever entered (no re-entry)
    realized: dict = field(default_factory=dict)       # UTC day -> realised net $
    halted: str | None = None
    _next_id: int = 1

    def __post_init__(self):
        self._pending_meta = {}                        # ticker -> entry signal while its BUY order is pending
        if self.cash is None:
            self.cash = self.config.starting_cash
            self.ledger.add(time.time(), "START", cash=self.cash, config=asdict(self.config), mode="PAPER")

    # ---- helpers -------------------------------------------------------------------------------------------
    def _day(self, ts):
        return time.strftime("%Y-%m-%d", time.gmtime(ts))

    def exposure(self):
        return len(self.positions) + sum(1 for o in self.orders.values() if o.action == "BUY")

    def _book(self, ts, net):
        d = self._day(ts)
        self.realized[d] = self.realized.get(d, 0.0) + net
        if self.realized[d] <= -self.config.daily_loss_cap and not self.halted:
            self.halted = "DAILY_LOSS_CAP"
            self.ledger.add(ts, "HALT", reason=self.halted, realized_today=self.realized[d])

    def _place(self, ts, ticker, side, action, qty, limit, reason):
        o = Order(self._next_id, ticker, side, action, qty, limit, ts, reason)
        self._next_id += 1
        self.orders[o.id] = o
        self.ledger.add(ts, "ORDER", ticker, side, qty, limit, None, self.cash, order=o.id, action=action, reason=reason)
        return o

    # ---- decisions -------------------------------------------------------------------------------------------
    def entry_size(self, ask, multiplier):
        q = int(self.config.max_entry_cost // ask) if ask else 0
        while q > 0 and q * ask + fee(ask, q, multiplier) > self.config.max_entry_cost + 1e-9:
            q -= 1
        return q

    def on_signal(self, ts, quote, signal):
        """signal: {ticker, side UP|DOWN, strategy, opens_ts, closes_ts}. Places at most one entry order."""
        c, t = self.config, signal["ticker"]
        why = None
        if self.halted:
            why = f"halted: {self.halted}"
        elif t in self.traded:
            why = "already traded this market"
        elif self.exposure() >= c.max_open_positions:
            why = "exposure limit"
        elif quote is None or quote.ticker != t or ts - quote.received_ts > c.stale_s or not quote.valid():
            why = "no fresh valid quote"
        elif not (c.entry_window_s[0] <= ts - signal["opens_ts"] <= c.entry_window_s[1]):
            why = "outside entry window"
        if why is None:
            ask, size = quote.ask(signal["side"])
            if ask is None or not (c.min_entry_price <= ask <= c.max_entry_price):
                why = f"ask {ask} outside [{c.min_entry_price}, {c.max_entry_price}]"
            else:
                q = self.entry_size(ask, quote.fee_multiplier)
                cost = q * ask + fee(ask, q, quote.fee_multiplier)
                if q < 1:
                    why = "budget below one contract"
                elif cost > self.cash:
                    why = "insufficient paper cash"
                else:
                    self.traded.add(t)
                    self._place(ts, t, signal["side"], "BUY", q, ask, signal["strategy"])
                    self._pending_meta[t] = signal
                    return True
        self.ledger.add(ts, "SKIP", t, signal.get("side"), detail_reason=why, strategy=signal.get("strategy"))
        return False

    def on_quote(self, ts, quote, emergency=False):
        """Confirm pending orders against this (later) quote, then manage open positions."""
        c = self.config
        fresh = quote is not None and ts - quote.received_ts <= c.stale_s and quote.valid()
        for o in list(self.orders.values()):
            if quote is None or quote.ticker != o.ticker:
                if ts - o.placed_ts > c.order_timeout_s:
                    self._expire(ts, o, "no quote")
                continue
            if not fresh or quote.received_ts < o.placed_ts + c.latency_s:
                if ts - o.placed_ts > c.order_timeout_s:
                    self._expire(ts, o, "stale or disconnected quotes")
                continue
            self._try_fill(ts, o, quote)
        if emergency and not self.halted:
            self.halted = "EMERGENCY_STOP"
            self.ledger.add(ts, "HALT", reason=self.halted)
        if fresh:
            pos = self.positions.get(quote.ticker)
            if pos and not any(o.ticker == pos.ticker and o.action == "SELL" for o in self.orders.values()):
                self._manage(ts, pos, quote, emergency)

    def _try_fill(self, ts, o, quote):
        price, size = (quote.ask(o.side) if o.action == "BUY" else quote.bid(o.side))
        ok = price is not None and (price <= o.limit + 1e-9 if o.action == "BUY" else price >= o.limit - 1e-9)
        qty = int(min(o.qty, math.floor(size))) if ok else 0
        del self.orders[o.id]
        if qty < 1:
            self.ledger.add(ts, "MISSED", o.ticker, o.side, o.qty, o.limit, None, self.cash, order=o.id, action=o.action,
                            seen_price=price, seen_size=size)
            if o.action == "BUY":
                self._pending_meta.pop(o.ticker, None)
            return
        f = fee(o.limit, qty, quote.fee_multiplier)
        if o.action == "BUY":
            cost = qty * o.limit + f
            self.cash -= cost
            sig = self._pending_meta.pop(o.ticker)
            self.positions[o.ticker] = Position(o.ticker, o.side, qty, cost, ts, sig["opens_ts"], sig["closes_ts"],
                                                sig["strategy"])
        else:
            pos = self.positions[o.ticker]
            proceeds = qty * o.limit - f
            self.cash += proceeds
            pos.exit_proceeds += proceeds
            pos.closed_qty += qty
        kind = "FILL" if qty == o.qty else "PARTIAL_FILL"
        self.ledger.add(ts, kind, o.ticker, o.side, qty, o.limit, f, self.cash, order=o.id, action=o.action,
                        requested=o.qty, reason=o.reason)
        if o.action == "SELL":
            pos = self.positions[o.ticker]
            if pos.closed_qty >= pos.qty:
                self._close(ts, pos, "SOLD")

    def _expire(self, ts, o, why):
        del self.orders[o.id]
        self.ledger.add(ts, "MISSED", o.ticker, o.side, o.qty, o.limit, None, self.cash, order=o.id, action=o.action,
                        reason=why)
        if o.action == "BUY":
            self._pending_meta.pop(o.ticker, None)

    def unrealized_net(self, pos, quote):
        bid, _ = quote.bid(pos.side)
        open_qty = pos.qty - pos.closed_qty
        if bid is None:
            return None
        return pos.exit_proceeds + open_qty * bid - fee(bid, open_qty, quote.fee_multiplier) - pos.entry_cost

    def _manage(self, ts, pos, quote, emergency):
        c = self.config
        if ts >= pos.closes_ts - c.exit_before_close_s:
            return                                                       # hold to official settlement
        bid, size = quote.bid(pos.side)
        net = self.unrealized_net(pos, quote)
        reason = None
        if emergency:
            reason = "EMERGENCY_STOP"
        elif net is not None and net >= c.profit_target_net:
            reason = "PROFIT_TARGET"
        elif net is not None and net <= -c.loss_limit_net:
            reason = "LOSS_LIMIT"
        elif ts - pos.opened_ts >= c.max_hold_s:
            reason = "MAX_HOLD"
        if reason and bid is not None and size >= 1:
            self._place(ts, pos.ticker, pos.side, "SELL", pos.qty - pos.closed_qty, bid, reason)

    def on_settlement(self, ts, ticker, outcome):
        """Official UP/DOWN outcome for a market whose position is still open (no fee at settlement)."""
        pos = self.positions.get(ticker)
        if not pos or outcome not in ("UP", "DOWN"):
            return
        for o in [o for o in self.orders.values() if o.ticker == ticker]:
            self._expire(ts, o, "market settled")
        open_qty = pos.qty - pos.closed_qty
        payout = float(open_qty) if outcome == pos.side else 0.0
        self.cash += payout
        pos.exit_proceeds += payout
        pos.closed_qty = pos.qty
        self.ledger.add(ts, "SETTLED", ticker, pos.side, open_qty, 1.0 if payout else 0.0, 0.0, self.cash, outcome=outcome)
        self._close(ts, pos, "SETTLED")

    def _close(self, ts, pos, how):
        net = pos.exit_proceeds - pos.entry_cost
        del self.positions[pos.ticker]
        self.ledger.add(ts, "CLOSED", pos.ticker, pos.side, pos.qty, None, None, self.cash, how=how, net=round(net, 4),
                        entry_cost=pos.entry_cost, proceeds=pos.exit_proceeds, held_s=ts - pos.opened_ts,
                        strategy=pos.strategy)
        self._book(ts, net)


def summary(events, starting_cash):
    """Realised performance from the ledger alone."""
    closed = [json.loads(e[8]) | {"ts": e[0]} for e in events if e[1] == "CLOSED"]
    nets = [c["net"] for c in closed]
    peak, dd, eq = 0.0, 0.0, 0.0
    for n in nets:
        eq += n; peak = max(peak, eq); dd = min(dd, eq - peak)
    orders = [e for e in events if e[1] == "ORDER"]
    fills = [e for e in events if e[1] in ("FILL", "PARTIAL_FILL")]
    return {"mode": "PAPER", "closed": len(nets), "wins": sum(1 for n in nets if n > 0),
            "losses": sum(1 for n in nets if n <= 0), "net_pnl": round(sum(nets), 4),
            "fees": round(sum(e[6] or 0 for e in fills), 4), "max_drawdown": round(dd, 4),
            "orders": len(orders), "fills": sum(1 for e in fills if e[1] == "FILL"),
            "partial_fills": sum(1 for e in fills if e[1] == "PARTIAL_FILL"),
            "missed": sum(1 for e in events if e[1] == "MISSED"),
            "fill_rate": round(len(fills) / len(orders), 4) if orders else None,
            "exits": {k: sum(1 for c in closed if c["how"] == k) for k in ("SOLD", "SETTLED")},
            "skips": sum(1 for e in events if e[1] == "SKIP"), "halts": [json.loads(e[8]) for e in events if e[1] == "HALT"],
            "starting_cash": starting_cash}
