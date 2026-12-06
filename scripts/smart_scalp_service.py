"""SMART SCALP - live SHADOW / PAPER service (BTC KXBTC15M only).

Never places, cancels or modifies a real order; holds no credentials and never talks to Telegram itself. Paper
notices (BUY / HOLD / EXIT / warnings / outcomes / final-5) are QUEUED into this service's own outbox
(scalp_notify.Outbox); a separate process (scalp_notify --run, unit kalshi-scalp-telegram) delivers them, clearly
labelled PAPER / UNVALIDATED, independent of the opening alerts. Separate from the 8768 production server.

Every 2 s: public Kalshi order book (depth 5) + Coinbase BTC-USD ticker -> one row in the same format the SCALP1
research uses, so live decisions call exactly the research functions (research_scalp.decision_features, fill and
fee rules). Several paper strategies run side by side, each allowed several positions per market (cooldown between
entries). Manually confirmed positions (dashboard form / JSON POST) get HOLD / EXIT assessments from the same
engine using YOUR entry price and quantity. At close - 300 s a FINAL 5-MINUTE outlook is logged and later scored
against the official outcome.

States: SYSTEM INACTIVE (feeds failing), INSUFFICIENT DATA (no strike/basis/volatility/fresh quote),
NO TRADE (data fine, no rule fires), BUY UP NOW / BUY DOWN NOW (paper signal), WAIT (cooldown / position cap).
"""
import http.client
import hashlib
import copy
import json
import math
import os
import sqlite3
import sys
import threading
import time
from bisect import bisect_left
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import scalp_alert_preview as preview  # noqa: E402
from scalp_live import LiveScalp  # noqa: E402
from scalp_horizons import HorizonJournal, scoreboard as horizon_scoreboard  # noqa: E402
from scalp_opportunity import ToxScanner, ChartScanner  # noqa: E402
from scalp_chart2 import CoinbaseHistory  # noqa: E402
from scalp_master import MasterShadow  # noqa: E402
from scalp_bidshadow import BidShadow  # noqa: E402
from scalp_relay import TestingRelay  # noqa: E402
from scalp_targets import TargetScalper  # noqa: E402
import sledgehammer_panel  # noqa: E402
import scalp_notify as notify  # noqa: E402
from scalp_account import market_close_ts  # noqa: E402

HOME = Path(os.environ.get("SCALP_HOME", str(Path.home() / "dual-ai-alerts" / "scalp")))
ALERTS = Path.home() / "dual-ai-alerts" / "sent.sqlite3"
PORT = int(os.environ.get("SCALP_PORT", "8770"))
TICK_S = 2.0
KALSHI_HOST = "api.elections.kalshi.com"
KALSHI_BASE = "/trade-api/v2"
UA = {"User-Agent": "btc-paper-research-client", "Accept": "application/json"}
FINAL5_AT_S = 600.0
FINAL5_GRACE_S = 10.0          # decision window after minute 10 (a slow Kalshi poll used to skip the call)
LIVE_FINAL5_GRACE_S = TICK_S * 2   # live-experimental profile keeps its strict 4 s window (not enabled)
FINAL5_QUOTE_LEAD_S = 2.0      # a quote observed up to this long before 10:00 counts as the minute-10 quote
FINAL5_NOTIFY_LATE_S = 30.0    # an unavailable-quote WAIT is sent only this soon after 10:00 (else recorded silently)
FINAL5_MAX_SPREAD = 0.10
STALE_S = 10.0
INACTIVE_S = 15.0
SPIKE_WINDOW_S = 120.0       # spike = within 120 s of a signal the side's executable bid allows >= +3c NET
SPIKE_NET = 0.03             # (both fees, 1 contract bought at the signalled ask); scored for every signal
ENTRY_COOLDOWN_S = 30.0      # position cap / outstanding cost / loss budget: research_scalp.entry_allowed
VALIDATION = {"status": "NOT_SUPPORTED", "label": "PAPER ONLY - SCALP1 retrospective TEST: no strategy supported; "
              "prospective paper run in progress"}

# Paper strategies = the SCALP1 selections FROZEN on development markets (research_artifacts/scalp1/selection_dev.json,
# sha256 19cd3361...), run prospectively exactly as registered. None was SUPPORTED on the retrospective TEST; the
# live run is the independent prospective check. S4 (engine edge) needs the 8768 engine and is not run here.
STRATEGIES = {
    "S1_DV_EDGE": {"rule": "S1_DV_EDGE", "param": 0.12, "exit": ("thesis", None, 0.20, 240),
                   "label": "fair value >= ask + 12c; exit when fair < ask, -20c stop, 240 s"},
    "S1_DV_EDGE_SETTLE": {"rule": "S1_DV_EDGE", "param": 0.12, "exit": ("settle", None, None, None),
                          "label": "fair value >= ask + 12c; hold to settlement"},
    "S2_MOMENTUM_LAG": {"rule": "S2_MOMENTUM_LAG", "param": 2.0, "exit": ("grid", 0.15, 0.20, 240),
                        "label": "BTC 30 s move >= 2 sigma, Kalshi lagging; +15c / -20c / 240 s"},
    "S2_MOMENTUM_LAG_SETTLE": {"rule": "S2_MOMENTUM_LAG", "param": 1.5, "exit": ("settle", None, None, None),
                               "label": "BTC 30 s move >= 1.5 sigma, Kalshi lagging; hold to settlement"},
    "S3_CHEAP_REVERSAL": {"rule": "S3_CHEAP_REVERSAL", "param": 1.5, "exit": ("grid", 0.03, 0.20, 120),
                          "label": "10-30c side turning; +3c / -20c / 120 s"},
    "S3_CHEAP_REVERSAL_SETTLE": {"rule": "S3_CHEAP_REVERSAL", "param": 1.0, "exit": ("settle", None, None, None),
                                 "label": "10-30c side turning; hold to settlement"},
    "S0_CONTROL": {"rule": "S0_CONTROL", "param": None, "exit": ("trail", 0.05, None, 240),
                   "label": "non-AI control: one entry per minute, sides alternating; trailing exit"},
    # SCALP3-PT (research_artifacts/scalp3/prereg_s1_profit_take.json, registered 2026-11-30T04:35Z): research arms
    # only. They never notify, never show a BUY preview and are kept out of the overall paper P&L.
    "S1_PT3": {"rule": "S1_DV_EDGE", "param": 0.12, "exit": ("grid", 0.03, 0.20, 120),
               "label": "SCALP3-PT arm (research only): S1 entry; first executable +3c net / -20c / 120 s"},
    "S0_PT3": {"rule": "S0_CONTROL", "param": None, "exit": ("grid", 0.03, 0.20, 120),
               "label": "SCALP3-PT Kalshi-only comparator: control entries; +3c / -20c / 120 s"},
}
RESEARCH_BOOKS = ("S1_PT3", "S0_PT3")
SIGNAL_BOOKS = [b for b in STRATEGIES if b != "S0_CONTROL" and b not in RESEARCH_BOOKS]
# exit policies of positions opened by earlier builds (their fills did not record the policy)
LEGACY_VERSION = "provisional-2026-11-29"   # events written before versions were recorded on every kind
LEGACY_POLICIES = {"provisional-2026-11-29": {"S1_DV_EDGE": ("grid", 0.05, 0.10, 120),
                                              "S2_MOMENTUM_LAG": ("grid", 0.05, 0.10, 60),
                                              "S3_CHEAP_REVERSAL": ("grid", 0.10, 0.10, 120),
                                              "S0_CONTROL": ("grid", 0.05, 0.10, 120)}}   # any of these firing shows a paper BUY on the page
STRATEGY_VERSION = "scalp1-frozen-dev-19cd3361"
TP_MODEL_PATH = Path(__file__).resolve().parent / "logistic_target_hit.json"   # SCALP2-P frozen predictor
TP_HORIZONS = ("30", "60", "120", "240")
# SCALP2-F: with a manual delay, genuine opportunities at "ask or better" fill 37% at 3 s, 31% at 5 s, 19% at 15 s
# (fills average 2-4c below the signalled ask) -> a BUY preview is stale 5 s after the signal.
SIGNAL_EXPIRY_S = 5.0
BUY_NOTICE_MIN_S = 60.0      # one PAPER BUY notice per (market, side) per minute; every signal is still recorded
HOLD_NOTICE_MIN_S = 180.0    # HOLD notices: on a state change only, at most this often per position
HOLD_NOTICE_FIRST_S = 30.0   # first HOLD notice no earlier than this after the fill
RISK_WARN_MARGIN = 0.02      # risk warning when the estimated net is within 2c of the hard stop
TIME_WARN_S = 30.0           # time warning this long before the registered maximum hold
# YOUR REAL positions: auto-synced READ-ONLY by kalshi-scalp-account (this process never sees the Kalshi key; it only
# reads that service's state file). The bot never buys or sells; it only reports.
ACCOUNT_STATE = "account_state.json"
ACCOUNT_SERVICE_DOWN_S = 15.0  # the account syncer's heartbeat rewrites its state every ~0.5 s
ACCOUNT_CLOCK_SKEW_S = 2.0     # a heartbeat newer than this loop's timestamp is current, not "from the future"
ACCOUNT_DATA_STALE_S = 15.0    # fills AND positions must have been read within this (heartbeat is not data)
SETTLE_NOTICE_MAX_S = 1800.0  # paper settlement summaries only within 30 min of the market close
REAL_STALE_REARM_S = 120.0     # a new DATA STALE alert needs >= this long continuously priced since the last one
REAL_STALE_MIN_GAP_S = 300.0   # and at most one DATA STALE alert per position per 5 minutes (flicker-proof)
STARTUP_GRACE_S = 30.0         # after an engine (re)start the first quotes are still arriving: no DATA STALE alert
REAL_DEFAULTS = {"target": 0.05, "risk_limit": 0.10}   # $ per contract, net of fees; scalp/account.json overrides
TP_TARGET, TP_STOP, TP_GRID_S = 0.05, 0.10, 15.0
TP_MODEL_SHA = "89b70a769112219d1b3094533de1145422900ab2567ba40fa72aefdb2bee8b0e"
TP_LABEL_VERSION = "executed-net-within-horizon-v2"


def load_tp_model(path=TP_MODEL_PATH):
    """Frozen SCALP2 logistic target-hit models (TRAIN-only fit). Returns (models, sha256) or (None, None)."""
    try:
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        return (json.loads(raw), digest) if digest == TP_MODEL_SHA else (None, None)
    except (OSError, ValueError):
        return None, None


def tp_predict(model, x):
    """Same transform as research_scalp2_export.predict (standardise, missing -> 0 + indicator)."""
    z = model["intercept"]
    n = len(model["features"])
    for i in range(n):
        v = x[i]
        miss = v is None or (isinstance(v, float) and not math.isfinite(v))
        z += model["coef"][i] * ((0.0 if miss else float(v)) - model["mu"][i]) / model["sd"][i]
        z += model["coef"][n + i] * (1.0 if miss else 0.0)
    return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))
EXECUTION_VERSION = "causal-quotes-v2"


def now_ts():
    return time.time()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class Http:
    """Persistent HTTPS connections (one per host) so TLS handshakes do not burn the shared CPU."""

    def __init__(self):
        self.conns = {}

    def get(self, host, path, timeout=4):
        for attempt in (0, 1):
            c = self.conns.get(host)
            if c is None:
                c = self.conns[host] = http.client.HTTPSConnection(host, timeout=timeout)
            try:
                c.request("GET", path, headers=UA)
                r = c.getresponse()
                body = r.read()
                if r.status != 200:
                    raise ValueError(f"HTTP {r.status} {host}{path[:60]}")
                return json.loads(body)
            except (http.client.HTTPException, OSError):
                c.close()
                self.conns.pop(host, None)
                if attempt:
                    raise


def discover(h, now):
    q = urlencode({"series_ticker": "KXBTC15M", "min_close_ts": int(now), "max_close_ts": int(now) + 1800,
                   "limit": 50})
    for raw in h.get(KALSHI_HOST, f"{KALSHI_BASE}/markets?{q}").get("markets", []):
        if not str(raw.get("ticker", "")).startswith("KXBTC15M-") or raw.get("status") not in ("open", "active"):
            continue
        if raw.get("strike_type") not in ("greater", "greater_or_equal", "above"):
            continue                       # never guess the YES -> UP mapping
        close = datetime.fromisoformat(raw["close_time"].replace("Z", "+00:00")).timestamp()
        opens = max(datetime.fromisoformat(raw["open_time"].replace("Z", "+00:00")).timestamp(), close - 900)
        strike = raw.get("floor_strike")
        if opens <= now < close and type(strike) in (int, float):
            return {"ticker": raw["ticker"], "opens": opens, "closes": close, "strike": float(strike)}
    return None


def parse_book(data):
    """Kalshi lists YES bids and NO bids (ascending); UP ask = 1 - best NO bid (size = that NO bid's size)."""
    data = data if isinstance(data, dict) else {}
    fp = data.get("orderbook_fp")
    if isinstance(fp, dict):
        yes, no, scale = fp.get("yes_dollars") or [], fp.get("no_dollars") or [], 1.0
    else:
        ob = data.get("orderbook")
        ob = ob if isinstance(ob, dict) else {}
        yes, no, scale = ob.get("yes") or [], ob.get("no") or [], 100.0

    def lv(levels):
        out, duplicates = {}, set()
        for level in levels if isinstance(levels, list) else ():
            if not isinstance(level, (tuple, list)) or len(level) != 2:
                continue
            if any(type(value) is bool for value in level):
                continue
            try:
                p, n = float(level[0]) / scale, float(level[1])
            except (TypeError, ValueError, OverflowError):
                continue
            if 0 < p < 1 and math.isfinite(n) and n > 0:
                if p in out and n != out[p]:
                    duplicates.add(p)
                out[p] = n
        return sorted((p, n) for p, n in out.items() if p not in duplicates)
    y, n = lv(yes), lv(no)
    yb, ys = (y[-1] if y else (None, None))
    nb, ns = (n[-1] if n else (None, None))
    if yb is not None and nb is not None and yb + nb > 1 + 1e-9:
        return {**dict.fromkeys(sc.QUOTE_COLS), "up_bid_depth5": 0.0, "down_bid_depth5": 0.0}
    q = {"ub": yb, "ubs": ys, "db": nb, "dbs": ns,
         "ua": None if nb is None else round(1 - nb, 4), "uas": ns,
         "da": None if yb is None else round(1 - yb, 4), "das": ys,
         "up_bid_depth5": sum(s for _, s in y[-5:]) if y else 0.0,
         "down_bid_depth5": sum(s for _, s in n[-5:]) if n else 0.0}
    return q


class Ledger:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.path = Path(path)
        try:   # WAL: the slow-work thread's long reads never block this writer (and vice versa)
            self.db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, book TEXT, ticker TEXT,"
            " side TEXT, qty REAL, price REAL, fee REAL, net REAL, detail TEXT);"
            "CREATE TABLE IF NOT EXISTS final5(ticker TEXT PRIMARY KEY, ts REAL, p_up_kalshi REAL, p_up_fair REAL,"
            " forecast TEXT, up_bid REAL, up_ask REAL, distance REAL, outcome TEXT, detail TEXT);"
            "CREATE TABLE IF NOT EXISTS final5_outcome_conflicts(ticker TEXT PRIMARY KEY);"
            "CREATE TRIGGER IF NOT EXISTS events_append_only BEFORE UPDATE ON events BEGIN"
            " SELECT RAISE(ABORT, 'append-only'); END;"
            "CREATE TRIGGER IF NOT EXISTS final5_prediction_immutable BEFORE UPDATE OF ticker,ts,p_up_kalshi,"
            "p_up_fair,forecast,up_bid,up_ask,distance,detail ON final5 BEGIN"
            " SELECT RAISE(ABORT, 'final5 prediction is immutable'); END;"
            "CREATE TRIGGER IF NOT EXISTS final5_outcome_once BEFORE UPDATE OF outcome ON final5 "
            "WHEN OLD.outcome IS NOT NULL OR NEW.outcome IS NULL OR NEW.outcome NOT IN ('UP','DOWN') BEGIN"
            " SELECT RAISE(ABORT, 'final5 outcome can only be recorded once'); END;"
            "CREATE TRIGGER IF NOT EXISTS final5_no_delete BEFORE DELETE ON final5 BEGIN"
            " SELECT RAISE(ABORT, 'final5 predictions are immutable'); END;")
        self.lock = threading.Lock()

    def add(self, ts, kind, book, ticker=None, side=None, qty=None, price=None, fee=None, net=None, **detail):
        with self.lock:
            cur = self.db.execute("INSERT INTO events(ts,kind,book,ticker,side,qty,price,fee,net,detail) "
                                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (ts, kind, book, ticker, side, qty, price, fee, net, json.dumps(detail, default=str)))
            self.db.commit()
            return cur.lastrowid


class Position:
    def __init__(self, pid, book, ticker, side, entry, qty, opened_t, opened_ts, exit_policy, manual=False):
        self.id, self.book, self.ticker, self.side, self.entry, self.qty = pid, book, ticker, side, entry, qty
        self.opened_t, self.opened_ts, self.exit_policy, self.manual = opened_t, opened_ts, exit_policy, manual
        self.best, self.worst, self.pending_exit, self.last = -math.inf, math.inf, None, None

    def to_dict(self):
        return {k: (None if isinstance(v, float) and not math.isfinite(v) else v)
                for k, v in self.__dict__.items() if not k.startswith("_")}


class Engine:
    """Paper books + manual positions for the live market. All prices from the live rows; fills causal."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.market, self.rows, self.times = None, [], []
        self.horizons = None
        self.tox = ToxScanner(ledger)        # SHADOW continuous opportunity scanner (frozen XEX-TOX)
        try:
            self.tox.restore()
        except sqlite3.Error:
            pass
        self.tox_summary, self.tox_summary_at = {}, 0.0
        self.chart = ChartScanner(ledger)    # SHADOW scanner for the frozen XEX-CHART2 (Engine A)
        try:
            self.chart.restore()
        except sqlite3.Error:
            pass
        self.chart_summary, self.chart_summary_at = {}, 0.0
        self.cb_history = None               # per-second Coinbase rows for CHART2 (created in main())
        self.master = None                   # SHADOW master decision recorder (created in main())
        self.bidshadow = None                # BIDSHADOW-1 anchored 120 s bid quantiles (research, created in main())
        self.master_last = None
        self.targets = None                  # live BUY/SELL with model-produced targets (created in main())
        self.targets_summary, self.targets_summary_at = {}, 0.0
        self.horizon_view = None
        self.horizon_scores = None
        self.horizon_scored_at = None
        self.horizon_notice_ticker = None
        self.positions = {}          # id -> Position
        self.pending_entries = []    # (book, side, decided_t, limit, qty)
        self.last_entry = {}         # (book, ticker) -> t
        self.session = {}            # (book, ticker) -> net
        self.state = {"status": "STARTING"}
        self.previews = []
        self.lock = threading.Lock()
        self.final5_done = set()
        self.spike_watch = []        # [book, ticker, side, ask, t0, best_net, signal_event_id]
        self.spike_coverage = {}
        self.tp_model, self.tp_sha = load_tp_model()
        self.tp_watch = []           # SCALP2-P predictions awaiting a causal label
        self.tp_done = set()         # (ticker, grid index)
        self.last_ok = 0.0
        self.errors = []
        self.outbox = None           # scalp_notify.Outbox (set by main); None = notices disabled (tests, research)
        self.last_buy_notice = {}    # (ticker, side) -> t
        self.hold_notice = {}        # position id -> (state, t)
        self.active_signal = None
        self.stale_since = None
        self.account = {"health": "NOT_INSTALLED", "open": [], "closed": []}
        self.account_mtime = None
        self.real_hold = {}          # cycle id -> (state, t)
        self.live_enabled = False
        self.live_scalp = LiveScalp(ledger)
        self.live_final5 = None
        self.real_stale = {}         # cycle id -> stale episode start
        self.real_stale_last = {}    # cycle id -> last DATA STALE alert time
        self.real_priced = {}        # cycle id -> start of the current continuously-priced stretch
        self.acct_hb_down, self.acct_hb_up, self.acct_hb_alerted = None, None, False
        self.started_at = None       # first real-position evaluation (start-up grace for stale-quote alerts)

    def notify(self, ts, kind, key, text, **kw):
        """Queue a paper notice (never sends; never raises into the trading loop). True if newly queued."""
        if self.outbox is None or (self.live_enabled != (kind in notify.LIVE_KINDS)):
            return False
        try:
            ticker = kw.pop("ticker", self.market["ticker"] if self.market else None)
            if kind in (notify.TESTING_BUY, notify.TESTING_SELL):
                if self.market is None or ticker != self.market["ticker"]:
                    self.errors = (self.errors + [f"{iso(ts)} stale TESTING signal dropped for {ticker}"])[-5:]
                    return False
                kw.setdefault("expires_at", self.market["closes"])
            if kind in notify.POSITION_ADVICE and self.rows and self.market and ticker == self.market["ticker"]:
                kw.setdefault("expires_at", self.market["opens"] + self.rows[-1]["quote_t"] + sc.MAX_QUOTE_AGE_S)
            return self.outbox.queue(ts, kind, key, text, ticker=ticker,
                                     market_opens=self.market["opens"] if self.market else None, **kw)
        except Exception as exc:  # noqa: BLE001
            self.errors = (self.errors + [f"{iso(ts)} notice queue unavailable: {type(exc).__name__}"])[-5:]
            return False

    def invalidate_position_notices(self, pos):
        if self.outbox is not None:
            try:
                self.outbox.invalidate_position(pos.ticker, pos.id)
            except Exception as exc:  # noqa: BLE001 - like notify(): never raises into the paper loop
                self.errors = (self.errors + [f"position notice cleanup unavailable: {type(exc).__name__}"])[-5:]

    # ---------------------------------------------------------------- feed
    def new_market(self, m, ts=None):
        ts = now_ts() if ts is None else ts
        for book, side, decided, limit, qty in self.pending_entries:
            self.ledger.add(ts, "PAPER_MISSED", book, self.market["ticker"] if self.market else None, side, qty,
                            None, decided_t=decided, limit=limit, reason="market closed before a fill",
                            version=STRATEGY_VERSION, execution_version=EXECUTION_VERSION)
        self.market, self.rows, self.times = m, [], []
        self.live_scalp.new_market(m, ts)
        self.tox.new_market(m["ticker"])
        self.chart.new_market(m["ticker"])
        with self.ledger.lock:
            prior = self.ledger.db.execute("SELECT forecast FROM final5 WHERE ticker=?", (m["ticker"],)).fetchone()
        self.live_final5 = prior[0] if prior else None
        self.pending_entries = []
        self.tp_done = {key for key in self.tp_done if key[0] == m["ticker"]}
        self.last_entry = {key: value for key, value in self.last_entry.items() if key[1] == m["ticker"]}
        self.session = {key: value for key, value in self.session.items() if key[1] == m["ticker"]}
        seen = ts - m["opens"]
        self.ledger.add(ts, "MARKET", "system", m["ticker"], strike=m["strike"], opens=iso(m["opens"]),
                        closes=iso(m["closes"]), first_seen_s_after_open=round(seen, 1),
                        opening_anchor="available" if seen <= sc.BASIS_MAX_T_S else "UNAVAILABLE (started mid-market)")

    def add_row(self, ts, quote, ref, ref_ts, *, quote_received_at=None):
        t = ts - self.market["opens"]
        quote_received_at = ts if quote_received_at is None else quote_received_at
        if (not self.market["opens"] <= quote_received_at <= ts < self.market["closes"]
                or (self.times and t <= self.times[-1])):
            return False
        ref_age = ts - ref_ts if ref_ts is not None else None
        row = {"t": t, "engine": None, "quote_age": ts - quote_received_at,
               "quote_t": quote_received_at - self.market["opens"],
               "ref": sc.num(ref, 1) if ref_age is not None and 0 <= ref_age <= 5 else None,
               "ref_age": ref_age, "strike": self.market["strike"],
               **{k: quote.get(k) for k in sc.QUOTE_COLS}, **{f: None for f in sc.FEATURES},
               "depth": {"up": quote.get("up_bid_depth5"), "down": quote.get("down_bid_depth5")}}
        self.rows.append(row)
        self.times.append(row["t"])
        self.horizon_view = None
        if self.horizons:
            try:
                self.horizon_view = self.horizons.observe(self.market, ts, quote_received_at, row, btc_ts=ref_ts)
            except sqlite3.Error as exc:
                self.errors = (self.errors + [f"horizon journal unavailable: {type(exc).__name__}"])[-5:]
        return True

    def maybe_horizon_notice(self, ts, config):
        view = self.horizon_view
        kind = notify.RESEARCH_FORECAST
        if (not view or self.live_enabled or not config.get("enabled") or kind not in config.get("kinds", ())
                or view["ticker"] == self.horizon_notice_ticker or view["prediction_at"] != ts
                or any(book["bid"] is None or book["ask"] is None for book in view["contracts"].values())):
            return
        if notify.quiet(ts, self.market["opens"], [*config.get("quiet_windows", ()),
                                                    *notify.DEFAULT_CONFIG["quiet_windows"]]):
            return
        deadlines = [f["prediction_expires_at"] for book in view["contracts"].values()
                     for f in book["forecasts"].values() if f["bid_direction"] != "WAIT"]
        expiry = min([view["quote_expires_at"], *deadlines])
        if ts + notify.RESEARCH_TIMEOUT_S >= expiry:
            return
        text = notify.research_forecast(view)
        if text and self.notify(ts, kind, f"{kind}|{view['ticker']}", text, expires_at=expiry):
            self.horizon_notice_ticker = view["ticker"]

    # ---------------------------------------------------------------- decisions
    def features(self, t, side, *, basis_sigma=None):
        if not self.rows or not self.usable_quote(t):
            return None
        return sc.decision_features(self.market, self.rows, self.times, t, side, basis_sigma=basis_sigma)

    def usable_quote(self, t, not_before=0):
        quote_t = self.rows[-1]["quote_t"]
        return not_before <= quote_t <= t <= quote_t + sc.MAX_QUOTE_AGE_S

    def live_extra(self, t, side):
        def at(tt):
            i = sc.last_at_or_before(self.times, tt)
            return self.rows[i] if i >= 0 else None

        def mid(r):
            if r is None:
                return None
            a, b = r[sc.SIDES[side][0]], r[sc.SIDES[side][2]]
            return None if a is None or b is None else (a + b) / 2
        now = at(t)
        m_now = mid(now)
        out = {}
        for lb in (5, 15, 60):
            m = mid(at(t - lb))
            out[f"cmom{lb}"] = None if m is None or m_now is None else m_now - m
        r5 = at(t - 5)
        a_now = now[sc.SIDES[side][0]] if now else None
        a5 = r5[sc.SIDES[side][0]] if r5 else None
        out["ask_chg5"] = None if a_now is None or a5 is None else a_now - a5
        out["secs_left"] = 900 - t
        return out

    def tp_step(self, ts, t, feats):
        """SCALP2-P: predict at each 15 s grid point (within 5 s of it), then label causally on fresh quotes."""
        m, last = self.market, self.rows[-1]
        k = int(t // TP_GRID_S)
        if (self.tp_model and 1 <= k <= int(sc.LAST_DECISION_S // TP_GRID_S) and t - k * TP_GRID_S <= 5.0
                and (m["ticker"], k) not in self.tp_done and self.usable_quote(t)):
            self.tp_done.add((m["ticker"], k))
            for side in sc.SIDES:
                f = feats.get(side)
                if f is None or f.get("ask") is None:
                    continue
                d = {**f, **self.live_extra(t, side)}
                ps = {}
                for h in TP_HORIZONS:
                    mdl = self.tp_model["models"][h]
                    ps[h] = round(tp_predict(mdl, [d.get(name) for name in mdl["features"]]), 5)
                feature_names = self.tp_model["models"][TP_HORIZONS[0]]["features"]
                pid = self.ledger.add(ts, "TARGET_PREDICTION", "SCALP2P", m["ticker"], side, 1, f["ask"],
                                      grid_t=k * TP_GRID_S, t=t, p=ps, model_sha256=self.tp_sha,
                                      missing_features=[name for name in feature_names if sc.num(d.get(name)) is None],
                                      label_version=TP_LABEL_VERSION,
                                      execution_version=EXECUTION_VERSION)
                self.tp_watch.append({"id": pid, "ticker": m["ticker"], "side": side, "ask": f["ask"], "t": t,
                                      "fill": None, "fill_t": None, "res": dict.fromkeys(TP_HORIZONS),
                                      "last_bid_t": None, "arrival": {}, "finished": set()})
        keep = []
        for w in self.tp_watch:
            done = None
            if w["ticker"] != m["ticker"]:
                done = "rollover"
            else:
                ask_k, size_k = sc.SIDES[w["side"]][0], sc.SIDES[w["side"]][1]
                bid_k, bsz_k = sc.SIDES[w["side"]][2], sc.SIDES[w["side"]][3]
                arrival = w["t"] + sc.LATENCY_S
                if w["fill"] is None:
                    if t > arrival + sc.FILL_WINDOW_S:
                        done = "entry_unobserved"
                    elif self.usable_quote(t, arrival) and last[ask_k] is not None and last[size_k] is not None:
                        a = last[ask_k]
                        if 0 < a <= w["ask"] + 1e-9 and a < 1 and last[size_k] >= 1:
                            w["fill"], w["fill_t"] = a, last["quote_t"]
                            w["last_bid_t"] = w["fill_t"]
                        else:
                            done = "unfilled"
                else:
                    done = self.tp_exit_step(w, t, last[bid_k], last[bsz_k])
            if done is None:
                keep.append(w)
                continue
            self.ledger.add(ts, "TARGET_PREDICTION_OUTCOME", "SCALP2P", w["ticker"], w["side"], 1, w["fill"],
                            prediction_id=w["id"], status=done, filled=w["fill"] is not None if done != "rollover"
                            or w["fill"] is not None else None,
                            hits=w["res"], label_version=TP_LABEL_VERSION, execution_version=EXECUTION_VERSION)
        self.tp_watch = keep

    def tp_exit_step(self, watch, t, bid, size):
        quote_t = self.rows[-1]["quote_t"]
        last_bid_t = watch["last_bid_t"]
        observed = (self.usable_quote(t) and last_bid_t < quote_t and bid is not None and 0 < bid < 1
                    and size is not None)
        net = sc.exit_net(bid, watch["fill"], 1.0) if observed and size >= 1 else None
        for horizon in TP_HORIZONS:
            if horizon in watch["finished"]:
                continue
            deadline = min(watch["fill_t"] + float(horizon), sc.LAST_EXIT_S)
            arrival = watch["arrival"].get(horizon)
            if t > deadline and not (observed and quote_t <= deadline):
                if arrival is None and deadline - last_bid_t <= STALE_S:
                    watch["res"][horizon] = False
                watch["finished"].add(horizon)
            elif t - last_bid_t > STALE_S:
                watch["finished"].add(horizon)
            elif net is not None and quote_t <= deadline:
                if arrival is not None and quote_t >= arrival:
                    watch["res"][horizon] = net >= TP_TARGET - 1e-9
                    watch["finished"].add(horizon)
                elif arrival is None and net >= TP_TARGET - 1e-9:
                    watch["arrival"][horizon] = t + sc.LATENCY_S
                elif arrival is None and net <= -TP_STOP + 1e-9:
                    watch["res"][horizon] = False
                    watch["finished"].add(horizon)
        if observed:
            watch["last_bid_t"] = quote_t
        if len(watch["finished"]) == len(TP_HORIZONS):
            return "labelled" if all(v is not None for v in watch["res"].values()) else "unscored_exit"
        return None

    def fires(self, name, f, t):
        if f is None or f.get("ask") is None:
            return False
        book, p = name, STRATEGIES[name]["param"]
        name = STRATEGIES[name]["rule"]
        if name == "S0_CONTROL":   # cadence per book, so every control-rule book takes its own one entry per minute
            return int(t // 60) != int(self.last_entry.get((book, self.market["ticker"]), -999) // 60)
        if name == "S1_DV_EDGE":
            return f["edge"] is not None and f["edge"] >= p
        if name == "S2_MOMENTUM_LAG":
            return f["ret30"] is not None and f["qmom30"] is not None and f["ret30"] >= p and f["qmom30"] <= 0.02
        if name == "S3_CHEAP_REVERSAL":
            return (0.10 <= f["ask"] <= 0.30 and f["ret120"] is not None and f["ret15"] is not None
                    and f["ret120"] <= -1 and f["ret15"] >= p)
        return False

    def open_count(self, book):
        return sum(1 for p in self.positions.values() if p.book == book and p.ticker == self.market["ticker"])

    def step(self, ts):
        m = self.market
        t = ts - m["opens"]
        fm = 1.0
        out = {"ticker": m["ticker"], "elapsed_s": round(t, 1), "seconds_left": int(max(0, m["closes"] - ts)),
               "strike": m["strike"], "books": {}}
        if ts >= m["closes"]:
            return {**out, "status": "NO TRADE"}
        last = self.rows[-1]
        out["quote"] = {k: last.get(k) for k in sc.QUOTE_COLS}
        out["quote"]["depth5"] = last.get("depth")
        out["quote_received_at"] = iso(m["opens"] + last["quote_t"])
        out["btc"] = last["ref"]
        basis_sigma = sc.basis_and_sigma(self.rows, self.times, t) if self.usable_quote(t) else None
        feats = {side: self.features(t, side, basis_sigma=basis_sigma) for side in sc.SIDES}
        out["fair_up"] = feats["UP"]["fair"] if feats["UP"] else None
        out["quote_age_s"] = round(t - last["quote_t"], 1) if last.get("quote_t") is not None else None
        try:
            self.tp_step(ts, t, feats)
        except Exception as exc:  # noqa: BLE001 - measurement must never stop the paper books
            self.errors = (self.errors + [f"{iso(ts)} SCALP2-P {type(exc).__name__}: {str(exc)[:100]}"])[-5:]
        # 1) pending entries: fill on the first quote >= decision + latency, at ask <= limit with size
        still = []
        for book, side, decided, limit, qty in self.pending_entries:
            ask_k, size_k = sc.SIDES[side][0], sc.SIDES[side][1]
            arrival = decided + sc.LATENCY_S
            expired = t > arrival + sc.FILL_WINDOW_S
            a, sz = last[ask_k], last[size_k]
            available = self.usable_quote(t, arrival) and a is not None and sz is not None
            if not expired and not available:
                still.append((book, side, decided, limit, qty))
                continue
            if not expired and 0 < a <= limit + 1e-9 and a < 1 and sz >= qty:
                pid = self.ledger.add(ts, "PAPER_FILL", book, m["ticker"], side, qty, a, sc.fee(a, qty, fm),
                                      decided_t=decided, fill_delay=t - decided, version=STRATEGY_VERSION,
                                      execution_version=EXECUTION_VERSION, quote_t=last["quote_t"],
                                      exit_policy=list(STRATEGIES[book]["exit"]))
                self.positions[pid] = Position(pid, book, m["ticker"], side, a, qty, t, ts,
                                               STRATEGIES[book]["exit"])
                self.positions[pid].concurrent = any(p.book == book and p.ticker == m["ticker"] and p.id != pid
                                                     for p in self.positions.values())
            else:
                self.ledger.add(ts, "PAPER_MISSED", book, m["ticker"], side, qty, a if available else None,
                                version=STRATEGY_VERSION, execution_version=EXECUTION_VERSION,
                                decided_t=decided, limit=limit, reason="no executable quote in fill window"
                                if expired else "first eligible quote failed price or depth")
        self.pending_entries = still
        # 2) manage open positions (paper and manual)
        for pos in list(self.positions.values()):
            if pos.ticker != m["ticker"]:
                continue
            out_p = self.manage(pos, t, ts, feats[pos.side], fm)
            if pos.manual:
                out.setdefault("manual", []).append(out_p)
        # 2b) spike scoring of earlier signals (executable bid with displayed size >= 1)
        keep = []
        for w in self.spike_watch:
            book_, tk, side_, ask_, t0, best, sid = w
            covered_through, continuous = self.spike_coverage.get(sid, (t0, True))
            deadline = t0 + SPIKE_WINDOW_S
            if tk == m["ticker"]:
                b_, bs_ = last[sc.SIDES[side_][2]], last[sc.SIDES[side_][3]]
                quote_t = last["quote_t"]
                if (self.usable_quote(t) and covered_through < quote_t <= min(deadline, 899)
                        and b_ is not None and bs_ is not None):
                    continuous = continuous and quote_t - covered_through <= STALE_S
                    covered_through = quote_t
                    if bs_ >= 1:
                        w[5] = best = max(best, sc.exit_net(b_, ask_, fm))
            if tk != m["ticker"] or t - t0 >= SPIKE_WINDOW_S or t >= 899:
                hit = best >= SPIKE_NET - 1e-9
                enough = continuous and deadline - covered_through <= STALE_S
                self.ledger.add(ts, "SIGNAL_OUTCOME", book_, tk, side_, 1, ask_, signal_id=sid,
                                version=STRATEGY_VERSION, execution_version=EXECUTION_VERSION,
                                spike=hit if hit or (enough and best != -math.inf) else None,
                                best_net=None if best == -math.inf else round(best, 4),
                                window_s=round(min(t - t0, SPIKE_WINDOW_S), 1) if tk == m["ticker"] else None)
                self.spike_coverage.pop(sid, None)
            else:
                self.spike_coverage[sid] = covered_through, continuous
                keep.append(w)
        self.spike_watch = keep
        # 3) entries
        data_ok = all(feats[s] is not None and all(feats[s][key] is not None for key in ("fair", "ask", "bid"))
                      for s in sc.SIDES)
        status = "INSUFFICIENT DATA" if not data_ok else "NO TRADE"
        fired = {}
        if t > sc.LAST_DECISION_S:
            status = "NO TRADE"
        for book in STRATEGIES:
            key = (book, m["ticker"])
            cands = []
            for side in sc.SIDES:
                f = feats[side]
                if f is None or (STRATEGIES[book]["rule"] == "S1_DV_EDGE" and f.get("fair") is None):
                    continue
                if self.fires(book, f, t):
                    # the non-AI control alternates sides by minute (unbiased baseline), others take the stronger side
                    s = ((1.0 if (side == "UP") == (int(t // 60) % 2 == 0) else 0.0) if STRATEGIES[book]["rule"] == "S0_CONTROL"
                         else sc_score(STRATEGIES[book]["rule"], f))
                    cands.append((s, side, f))
            bstate = "NO TRADE" if cands == [] else "SIGNAL"
            if cands and (t < sc.FIRST_DECISION_S or t > sc.LAST_DECISION_S):
                bstate = "NO TRADE"
            elif cands and t - self.last_entry.get(key, -1e9) < ENTRY_COOLDOWN_S:
                bstate = "WAIT"
            if bstate == "SIGNAL":
                _, side, f = max(cands, key=lambda c: c[0])
                open_pos = ([(p.entry, p.qty) for p in self.positions.values()
                             if p.book == book and p.ticker == m["ticker"]]
                            + [(lim, q) for b, _, _, lim, q in self.pending_entries if b == book])
                stop = STRATEGIES[book]["exit"][2]
                ok, why = sc.entry_allowed(open_pos, self.session.get(key, 0.0), f["ask"], 1, stop, fm)
                if not ok:
                    bstate = "WAIT"
                    out.setdefault("blocked", {})[book] = why
            if bstate == "SIGNAL":
                self.pending_entries.append((book, side, t, f["ask"], 1))
                self.last_entry[key] = t
                sid = self.ledger.add(ts, "PAPER_SIGNAL", book, m["ticker"], side, 1, f["ask"], t=t,
                                      features={k: v for k, v in f.items() if not k.startswith("micro_")},
                                      version=STRATEGY_VERSION, execution_version=EXECUTION_VERSION)
                self.spike_watch.append([book, m["ticker"], side, f["ask"], t, -math.inf, sid])
                ask_size = last[sc.SIDES[side][1]]
                if book in SIGNAL_BOOKS and ask_size is not None and ask_size >= 1:
                    ex = STRATEGIES[book]["exit"]
                    fired.setdefault(side, []).append((book, tuple(ex), f["ask"]))
                    tgt = ex[1] if ex[1] is not None else 0.10
                    expires_at = iso(min(ts + SIGNAL_EXPIRY_S, m["opens"] + last["quote_t"] + sc.MAX_QUOTE_AGE_S))
                    self.preview(ts, preview.buy_alert(
                        m["ticker"], side, f["ask"], last[sc.SIDES[side][1]] or 0,
                        f["ask"] + tgt + 0.04, min(0.99, f["ask"] + tgt + 0.10),
                        (30, ex[3] or 900), ex[2] or f["ask"],
                        expires_at, VALIDATION)
                        + f"\n[PAPER {book}: would say BUY {side} NOW at {round(f['ask'] * 100)}¢]")
                    status = f"BUY {side} NOW"
                    out["signal_book"] = book
                    out["signal_expires_at"] = expires_at
            out["books"][book] = bstate
            if book in SIGNAL_BOOKS and bstate == "WAIT" and status == "NO TRADE":
                status = "WAIT"
        out["status"] = status
        for side, books in fired.items():
            expiry = min(ts + SIGNAL_EXPIRY_S, m["opens"] + last["quote_t"] + sc.MAX_QUOTE_AGE_S, m["closes"])
            ask_k, size_k, bid_k, bsz_k = sc.SIDES[side][:4]
            self.active_signal = {"ticker": m["ticker"], "side": side, "ask": books[0][2], "books": [b[0] for b in books],
                                  "signal_at": iso(ts), "signal_ts": ts, "expires_ts": expiry,
                                  "expires_at": iso(expiry)}
            if t - self.last_buy_notice.get((m["ticker"], side), -1e9) < BUY_NOTICE_MIN_S:
                continue
            self.last_buy_notice[(m["ticker"], side)] = t
            self.notify(ts, "PAPER_BUY", f"BUY|{m['ticker']}|{side}|{t:.1f}", notify.paper_buy(
                m["ticker"], side, books[0][2], last[size_k], last[bid_k], last[bsz_k], ts, expiry,
                [(b, ex) for b, ex, _ in books], VALIDATION["label"]),
                book=",".join(b for b, _, _ in books), expires_at=expiry)
        if self.live_enabled:
            try:
                self.live_scalp.step(
                    ts, last, feats, lambda side: self.fires("S1_DV_EDGE", feats[side], t),
                    self.notify, lambda key: self.outbox.buy_delivered_at(key) if self.outbox is not None else None,
                )
                self.maybe_live_final5(ts, feats)
            except sqlite3.Error as exc:
                self.errors = (self.errors + [f"live signal journal unavailable: {type(exc).__name__}"])[-5:]
        # 4) final 5-minute outlook
        elif (FINAL5_AT_S <= t <= FINAL5_AT_S + FINAL5_GRACE_S and
                self.usable_quote(t, FINAL5_AT_S - FINAL5_QUOTE_LEAD_S) and m["ticker"] not in self.final5_done):
            self.final5(ts, t, feats)
        elif (FINAL5_AT_S + FINAL5_GRACE_S < t <= FINAL5_AT_S + 60 and m["ticker"] not in self.final5_done
              and self.times and self.times[0] < FINAL5_AT_S):
            # watched the market through minute 10 but got no fresh quote in the window: an honest WAIT (never a
            # direction from older or later quotes; a restart after minute 10 still records nothing)
            self.final5(ts, t, {"UP": None}, unavailable=True)
        return out

    def manage(self, pos, t, ts, f, fm):
        """HOLD vs EXIT. Hard limits first (stop, time, end of market, stale data); then target; then thesis.
        A temporary loss alone is never an exit reason while it stays above the hard stop."""
        bid_k, bsz_k = sc.SIDES[pos.side][2], sc.SIDES[pos.side][3]
        last = self.rows[-1]
        bid, bsz = (last[bid_k], last[bsz_k]) if self.usable_quote(t) else (None, None)
        executable = bid is not None and 0 < bid < 1 and bsz is not None and bsz >= pos.qty
        net = sc.exit_net(bid, pos.entry, fm, pos.qty) if executable else None
        kind, target, stop, hold = pos.exit_policy
        if net is not None:
            pos.best, pos.worst = max(pos.best, net), min(pos.worst, net)
        reason = None
        if pos.pending_exit is not None:
            if executable and self.usable_quote(t, pos.pending_exit[0] + sc.LATENCY_S):
                self.close(pos, ts, bid, net, pos.pending_exit[1], fm, decided_t=pos.pending_exit[0],
                           decision_bid=pos.pending_exit[2], decision_net=pos.pending_exit[3])
                return {"id": pos.id, "action": "EXITED", "reason": pos.pending_exit[1]}
            return {"id": pos.id, "action": "EXIT NOW", "reason": pos.pending_exit[1]}
        if kind == "settle" and not pos.manual:
            return {"id": pos.id, "action": "HOLD", "reason": "held to settlement by the registered policy",
                    "bid": bid, "net_est": net}
        if pos.manual and not self.usable_quote(t):
            return {"id": pos.id, "action": "WAIT", "reason": "stale quote; executable price unavailable",
                    "bid": None, "net_est": None}
        self._warnings(pos, t, ts, net, bid, bsz, stop, hold, kind)
        if t - self.times[-1] > STALE_S or f is None:
            reason = "stale data"
        elif net is not None and stop is not None and net <= -stop * pos.qty:
            reason = "risk limit"
        elif t >= sc.LAST_EXIT_S:
            reason = "end of market"
        elif not pos.manual and t - pos.opened_t >= hold:
            reason = "time limit"
        elif kind == "grid" and net is not None and target is not None and net >= target * pos.qty:
            reason = "target reached"
        elif kind == "trail" and net is not None and pos.best >= target * pos.qty and net <= pos.best / 2:
            reason = "trailing profit protection"
        elif (kind == "thesis" and not pos.manual and f is not None and t >= getattr(pos, "_next_thesis", 0)
              and f.get("edge") is not None and f["edge"] < 0):
            reason = "thesis broken (fair value now below the ask)"
        elif (pos.manual and net is not None and net < 0 and f is not None
              and f.get("fair") is not None and f["fair"] < bid - 0.05):
            # advice for YOUR positions only; paper books follow exactly the registered target/stop/time policy
            reason = "thesis broken (fair value now below the bid by > 5¢)"
        if kind == "thesis" and t >= getattr(pos, "_next_thesis", 0):
            pos._next_thesis = t + 5.0                     # thesis checked every 5 s, as in the replay
        if reason:
            if pos.manual:
                if not executable:
                    return {"id": pos.id, "action": "WAIT", "reason": "no executable bid for confirmed size",
                            "bid": None, "net_est": None}
                text = preview.position_alert(pos.ticker, pos.side, pos.entry, pos.qty, bid, bsz, "EXIT NOW", reason,
                                              None, None, None, int(self.market["closes"] - ts),
                                              risk_net=stop * pos.qty if stop is not None else None)
                self.preview(ts, text, dedupe=(pos.id, "EXIT"))
                self.notify(ts, "MANUAL_EXIT", f"MEXIT|{pos.id}|{reason}", notify.paper_position(
                                "YOUR CONFIRMED POSITION · EXIT assessment", pos.to_dict(), bid, bsz, net,
                                reason, int(self.market["closes"] - ts)),
                            book="manual", position_id=pos.id, ticker=pos.ticker)
                return {"id": pos.id, "action": "EXIT NOW", "reason": reason, "bid": bid, "net_est": net}
            self.ledger.add(ts, "PAPER_EXIT_REQUEST", pos.book, pos.ticker, pos.side, pos.qty, bid,
                            position_id=pos.id, decided_t=t, decision_net=net, reason=reason,
                            version=getattr(pos, "version", STRATEGY_VERSION), execution_version=EXECUTION_VERSION)
            pos.pending_exit = (t, reason, bid, net)        # decision-time bid/net kept for diagnosis
            if pos.book in SIGNAL_BOOKS:
                self.notify(ts, "PAPER_EXIT", f"EXIT|{pos.id}", notify.paper_position(
                    "PAPER EXIT / SELL opportunity", pos.to_dict(), bid, bsz, net,
                    f"{reason} — paper sell at the executable bid after {sc.LATENCY_S:.0f} s",
                    int(self.market["closes"] - ts)), book=pos.book, position_id=pos.id, ticker=pos.ticker)
            return {"id": pos.id, "action": "EXIT NOW", "reason": reason}
        if pos.manual and not executable:
            return {"id": pos.id, "action": "WAIT", "reason": "no executable bid for confirmed size",
                    "bid": bid, "net_est": None}
        why = "setup intact" + ("" if f is None or f.get("fair") is None else
                                f" (fair {round(f['fair'] * 100)}¢ vs bid {round(bid * 100) if bid else '—'}¢)")
        if net is not None and net < 0 and stop is not None:
            why += f"; dip {net:+.2f} is above the {stop:.2f} risk limit"
        if pos.manual:
            text = preview.position_alert(pos.ticker, pos.side, pos.entry, pos.qty, bid, bsz, "HOLD", why,
                                          None, {"status": "PENDING"}, None, int(self.market["closes"] - ts),
                                          target_net=target * pos.qty if target is not None else None,
                                          risk_net=stop * pos.qty if stop is not None else None)
            self.preview(ts, text, dedupe=(pos.id, "HOLD", int(t // 60)))
            self._hold_notice(pos, t, ts, net, "MANUAL_HOLD", notify.paper_position(
                "YOUR CONFIRMED POSITION · HOLD assessment", pos.to_dict(), bid, bsz, net, why,
                int(self.market["closes"] - ts)))
        elif pos.book in SIGNAL_BOOKS:
            self._hold_notice(pos, t, ts, net, "PAPER_HOLD", notify.paper_position(
                "PAPER HOLD update", pos.to_dict(), bid, bsz, net, why, int(self.market["closes"] - ts)))
        return {"id": pos.id, "action": "HOLD", "reason": why, "bid": bid, "net_est": net}

    def _hold_notice(self, pos, t, ts, net, kind, text):
        """HOLD notices on meaningful state changes only (in profit / below entry / no executable bid)."""
        state = "NO BID" if net is None else "IN PROFIT" if net > 0 else "BELOW ENTRY"
        prev = self.hold_notice.get(pos.id)
        if t - pos.opened_t < HOLD_NOTICE_FIRST_S or (prev and (prev[0] == state or t - prev[1] < HOLD_NOTICE_MIN_S)):
            return
        self.hold_notice[pos.id] = (state, t)
        self.notify(ts, kind, f"HOLD|{pos.id}|{state}|{int(t)}", text, book=pos.book, position_id=pos.id,
                    ticker=pos.ticker)

    def _warnings(self, pos, t, ts, net, bid, bsz, stop, hold, kind):
        if pos.book not in SIGNAL_BOOKS and not pos.manual:
            return
        left = int(self.market["closes"] - ts)
        if net is not None and stop is not None and -stop * pos.qty < net <= -(stop - RISK_WARN_MARGIN) * pos.qty + 1e-9:
            body = notify.paper_position("RISK WARNING — near the hard stop", pos.to_dict(), bid, bsz, net,
                                         f"estimated net {net:+.2f} is within {RISK_WARN_MARGIN * 100:.0f}¢ of the "
                                         f"-{stop:.2f} risk limit", left)
            self.notify(ts, "MANUAL_RISK" if pos.manual else "RISK_WARNING", f"RISK|{pos.id}",
                        body, book=pos.book, position_id=pos.id,
                        ticker=pos.ticker)
        near_hold = not pos.manual and kind != "settle" and hold - TIME_WARN_S <= t - pos.opened_t < hold
        if pos.pending_exit is None and (near_hold or 0 < left <= 90):
            body = notify.paper_position("TIME WARNING", pos.to_dict(), bid, bsz, net,
                                         f"market closes in {left} s" if left <= 90 else
                                         f"registered maximum hold ({hold:.0f} s) ends in "
                                         f"{hold - (t - pos.opened_t):.0f} s", left)
            self.notify(ts, "TIME_WARNING", f"TIME|{pos.id}|{'close' if left <= 90 else 'hold'}",
                        body, book=pos.book, position_id=pos.id,
                        ticker=pos.ticker)

    def unrealized(self, pos, ts=None):
        """Estimated net if sold now at the executable bid (both fees); None if not the live market or no bid."""
        if not self.rows or self.market is None or pos.ticker != self.market["ticker"]:
            return None
        if ts is not None and (ts >= self.market["closes"] or not self.usable_quote(ts - self.market["opens"])):
            return None
        r = self.rows[-1]
        bid, bsz = r[sc.SIDES[pos.side][2]], r[sc.SIDES[pos.side][3]]
        if bid is None or bsz is None or bsz < pos.qty:
            return None
        return round(sc.exit_net(bid, pos.entry, 1.0, pos.qty), 4)

    def close(self, pos, ts, bid, net, reason, fm, **diag):
        policy, target, _, _ = pos.exit_policy
        self.ledger.add(ts, "PAPER_EXIT", pos.book, pos.ticker, pos.side, pos.qty, bid, sc.fee(bid, pos.qty, fm), net,
                        entry=pos.entry, hold_s=ts - pos.opened_ts, reason=reason, best=pos.best, worst=pos.worst,
                        target_net=target * pos.qty if policy == "grid" and target is not None else None,
                        version=getattr(pos, "version", STRATEGY_VERSION), execution_version=EXECUTION_VERSION,
                        position_id=pos.id,
                        concurrent_at_entry=getattr(pos, "concurrent", False), **diag)
        key = (pos.book, pos.ticker)
        self.session[key] = self.session.get(key, 0.0) + net
        self.positions.pop(pos.id, None)
        self.invalidate_position_notices(pos)
        if pos.book in SIGNAL_BOOKS:
            self.notify(ts, "PAPER_CLOSED", f"CLOSED|{pos.id}", notify.paper_closed(
                pos.to_dict(), bid, net, reason, ts - pos.opened_ts), book=pos.book, position_id=pos.id,
                ticker=pos.ticker)

    def restore(self, ts):
        """Rebuild open positions from the append-only ledger after a restart: a fill (or manual buy) whose id no
        exit/settlement references stays open. Exits written before position ids existed are matched FIFO by
        (book, market, side). Paper positions of a closed market settle at the official outcome when it arrives;
        manual positions stay listed until you confirm the sale."""
        with self.ledger.lock:
            ev = self.ledger.db.execute(
                "SELECT id, ts, kind, book, ticker, side, qty, price, detail FROM events WHERE kind IN ('PAPER_FILL',"
                "'PAPER_EXIT_REQUEST','PAPER_EXIT','PAPER_SETTLED','MANUAL_BUY_CONFIRMED',"
                "'MANUAL_SELL_CONFIRMED') ORDER BY id").fetchall()
        open_, fifo, pending_exits = {}, {}, {}
        for id_, t_, kind, book, ticker, side, qty, price, detail in ev:
            d = json.loads(detail or "{}")
            if kind in ("PAPER_FILL", "MANUAL_BUY_CONFIRMED"):
                open_[id_] = (t_, kind, book, ticker, side, qty, price, d)
                fifo.setdefault((book, ticker, side), []).append(id_)
                continue
            pid = d.get("position_id")
            if kind == "PAPER_EXIT_REQUEST":
                decision = sc.num(d.get("decided_t"), 0, 900)
                if (type(pid) is int and pid in open_ and open_[pid][2:5] == (book, ticker, side)
                        and decision is not None and t_ <= ts and isinstance(d.get("reason"), str)):
                    pending_exits.setdefault(pid, (decision, d["reason"], price, d.get("decision_net")))
                continue
            if pid is None:
                pid = next((x for x in fifo.get((book, ticker, side), []) if x in open_), None)
            open_.pop(pid, None)
        restored = []
        for pid, (t_, kind, book, ticker, side, qty, price, d) in open_.items():
            manual = kind == "MANUAL_BUY_CONFIRMED"
            if manual:
                policy = ("grid", d.get("target", 0.05), d.get("risk_limit", 0.10), 900)
                opened_t = d.get("opened_t", 0.0)
            else:
                policy = tuple(d.get("exit_policy") or LEGACY_POLICIES.get(d.get("version"), {}).get(book)
                               or STRATEGIES.get(book, {}).get("exit") or ("grid", 0.05, 0.10, 120))
                opened_t = (d.get("decided_t") or 0.0) + (d.get("fill_delay") or 0.0)
            if manual and isinstance(d.get("filled_at"), str):
                t_ = datetime.fromisoformat(d["filled_at"]).timestamp()
            self.positions[pid] = Position(pid, "manual" if manual else book, ticker, side, price, qty, opened_t, t_,
                                           policy, manual=manual)
            self.positions[pid].version = d.get("version", LEGACY_VERSION)
            self.positions[pid].pending_exit = pending_exits.get(pid)
            restored.append(pid)
        with self.ledger.lock:
            for book, ticker, net in self.ledger.db.execute(
                    "SELECT book, ticker, net FROM events WHERE kind IN ('PAPER_EXIT','PAPER_SETTLED') AND net IS NOT NULL"):
                self.session[(book, ticker)] = self.session.get((book, ticker), 0.0) + net
            for book, ticker, detail in self.ledger.db.execute(
                    "SELECT book, ticker, detail FROM events WHERE kind='PAPER_SIGNAL'"):
                t_sig = json.loads(detail or "{}").get("t")
                if t_sig is not None:
                    self.last_entry[(book, ticker)] = max(self.last_entry.get((book, ticker), -1e9), t_sig)
            self.final5_done |= {t for (t,) in self.ledger.db.execute("SELECT ticker FROM final5")}
            # signals interrupted by the restart: never silently dropped
            sigs = self.ledger.db.execute("SELECT id, book, ticker, side, price, detail FROM events "
                                          "WHERE kind='PAPER_SIGNAL'").fetchall()
            scored = {json.loads(d or "{}").get("signal_id") for (d,) in self.ledger.db.execute(
                "SELECT detail FROM events WHERE kind='SIGNAL_OUTCOME'")}
            resolved = set()
            for book, ticker, detail in self.ledger.db.execute(
                    "SELECT book, ticker, detail FROM events WHERE kind IN ('PAPER_FILL','PAPER_MISSED')"):
                dt = json.loads(detail or "{}").get("decided_t")
                if dt is not None:
                    resolved.add((book, ticker, round(dt, 3)))
        interrupted_spike, interrupted_fill = 0, 0
        for sid, book, ticker, side, price, detail in sigs:
            t_sig = json.loads(detail or "{}").get("t")
            if sid not in scored:
                self.ledger.add(ts, "SIGNAL_OUTCOME", book, ticker, side, 1, price, signal_id=sid, spike=None,
                                reason="UNSCORED: 120 s window interrupted by a restart",
                                version=json.loads(detail or "{}").get("version", LEGACY_VERSION))
                interrupted_spike += 1
            if t_sig is not None and (book, ticker, round(t_sig, 3)) not in resolved:
                self.ledger.add(ts, "PAPER_MISSED", book, ticker, side, 1, None, decided_t=t_sig,
                                reason="restart before a fill (pending entry void)",
                                version=json.loads(detail or "{}").get("version", LEGACY_VERSION))
                interrupted_fill += 1
        with self.ledger.lock:
            labelled = {json.loads(d or "{}").get("prediction_id") for (d,) in self.ledger.db.execute(
                "SELECT detail FROM events WHERE kind='TARGET_PREDICTION_OUTCOME'")}
            preds = self.ledger.db.execute(
                "SELECT id, ticker, side, detail FROM events WHERE kind='TARGET_PREDICTION'").fetchall()
        for pid_, tk_, side_, detail in preds:
            pred = json.loads(detail or "{}")
            grid_t = sc.num(pred.get("grid_t"), TP_GRID_S, sc.LAST_DECISION_S)
            if grid_t is not None and grid_t % TP_GRID_S == 0:
                self.tp_done.add((tk_, int(grid_t // TP_GRID_S)))
            if pid_ not in labelled:
                self.ledger.add(ts, "TARGET_PREDICTION_OUTCOME", "SCALP2P", tk_, side_, prediction_id=pid_,
                                status="unscored_restart", filled=None, hits={}, execution_version=EXECUTION_VERSION,
                                label_version=pred.get("label_version"))
        self.ledger.add(ts, "RESTART", "system", restored_positions=restored, unscored_signals=interrupted_spike,
                        voided_pending_entries=interrupted_fill,
                        note="open positions rebuilt from the ledger; pending (unfilled) entries are void")
        return restored

    def settle_leftovers(self, ts, outcomes):
        for pos in list(self.positions.values()):
            if pos.ticker in outcomes and not pos.manual:
                won = (outcomes[pos.ticker] == "UP") == (pos.side == "UP")
                net = pos.qty * ((1.0 if won else 0.0) - pos.entry) - sc.fee(pos.entry, pos.qty)
                self.ledger.add(ts, "PAPER_SETTLED", pos.book, pos.ticker, pos.side, pos.qty, 1.0 if won else 0.0, 0.0,
                                net, entry=pos.entry, position_id=pos.id, hold_s=ts - pos.opened_ts,
                                version=getattr(pos, "version", STRATEGY_VERSION),
                                reason=("held to settlement (policy)" if pos.exit_policy[0] == "settle"
                                        else "no executable exit before close; settled"))
                self.positions.pop(pos.id, None)
                self.invalidate_position_notices(pos)
                closes = pos.opened_ts - pos.opened_t + 900
                if pos.book in SIGNAL_BOOKS and 0 <= ts - closes <= SETTLE_NOTICE_MAX_S:
                    self.notify(ts, "PAPER_CLOSED", f"CLOSED|{pos.id}", notify.paper_closed(
                        pos.to_dict(), 1.0 if won else 0.0, net, "settled at the official outcome",
                        ts - pos.opened_ts), book=pos.book, position_id=pos.id, ticker=pos.ticker)

    def maybe_live_final5(self, ts, feats=None):
        if not self.live_enabled or self.market is None or self.live_final5 is not None:
            return
        t = ts - self.market["opens"]
        if not FINAL5_AT_S <= t < 900:
            return
        in_window = t <= FINAL5_AT_S + LIVE_FINAL5_GRACE_S
        if in_window:
            if feats is not None and self.usable_quote(t, FINAL5_AT_S):
                self.final5(ts, t, feats)
            return
        # Never reconstruct a directional forecast from a quote after the decision window.
        self.final5(ts, t, {"UP": None}, unavailable=True)

    def final5(self, ts, t, feats, *, unavailable=False):
        m = self.market
        last = self.rows[-1] if self.rows and not unavailable else {}
        ub, ua = last.get("ub"), last.get("ua")
        p_k = None if ub is None or ua is None or ua - ub > FINAL5_MAX_SPREAD else (ub + ua) / 2
        p_f = feats["UP"]["fair"] if feats["UP"] else None
        p = p_k
        forecast = "WAIT" if p is None else ("UP" if p >= 0.55 else "DOWN" if p <= 0.45 else "WAIT")
        dist = (last["ref"] - m["strike"]) if last.get("ref") is not None else None
        agree = ("fair-value model " + ("UP" if p_f >= 0.5 else "DOWN") if p_f is not None else "fair value n/a") + \
                (", Kalshi " + ("UP" if p_k >= 0.5 else "DOWN") if p_k is not None else "")
        with self.ledger.lock:
            inserted = self.ledger.db.execute("INSERT OR IGNORE INTO final5(ticker,ts,p_up_kalshi,p_up_fair,forecast,up_bid,up_ask,"
                                   "distance,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                                   (m["ticker"], ts, p_k, p_f, forecast, ub, ua, dist,
                                    json.dumps({"t": t, "execution_version": EXECUTION_VERSION,
                                                "unavailable_at_cutoff": unavailable,
                                                "opens_at": m["opens"],
                                                "quote_received_at": (m["opens"] + last["quote_t"]) if last else None})))
            self.ledger.db.commit()
        self.final5_done.add(m["ticker"])
        if not inserted.rowcount:
            return
        self.live_final5 = forecast
        if self.live_enabled:
            expiry = min(m["opens"] + FINAL5_AT_S + 20, m["closes"])
            if ts < expiry:
                self.notify(ts, "LIVE_FINAL5", f"LIVE_FINAL5|{m['ticker']}", notify.live_final5(m["ticker"], forecast),
                            expires_at=expiry)
            return
        p_dir = None if forecast == "WAIT" else (p if forecast == "UP" else 1 - p)   # probability of the call
        if unavailable:
            if t <= FINAL5_AT_S + FINAL5_NOTIFY_LATE_S:
                self.notify(ts, notify.PRED_FINAL5, f"PRED_FINAL5|{m['ticker']}",
                            notify.final5_call(m["ticker"], "WAIT", None, ts, None, unavailable=True))
            return
        self.preview(ts, text := preview.final5_alert(m["ticker"], forecast, p_dir,
                                              dist, ub, ua, last["db"], last["da"], agree,
                                              last["quote_age"] if p_k is not None else last["ref_age"],
                                              {"label": "retrospective holdout only (FRONTIER1 minute 10); "
                                                        "probability is unvalidated"}, None,
                                              remaining_s=m["closes"] - ts))
        self.notify(ts, notify.PRED_FINAL5, f"PRED_FINAL5|{m['ticker']}",
                    notify.final5_call(m["ticker"], forecast, p_dir, ts, self.final5_history(p_dir, m["ticker"])))

    def final5_history(self, p_call, exclude_ticker=None):
        """Measured hit rate of past directional FINAL 5 MIN calls whose Kalshi-implied probability fell in the same
        10-point band (prospective ledger records with an official outcome; the current market excluded)."""
        if p_call is None:
            return None
        band = min(9, int(p_call * 10))
        n = correct = 0
        with self.ledger.lock:
            rows = self.ledger.db.execute(
                "SELECT ticker, forecast, outcome, p_up_kalshi FROM final5 WHERE forecast IN ('UP','DOWN') "
                "AND outcome IN ('UP','DOWN') AND p_up_kalshi IS NOT NULL").fetchall()
        for ticker, fc, outcome, p_up in rows:
            if ticker == exclude_ticker:
                continue
            p = p_up if fc == "UP" else 1 - p_up
            if min(9, int(p * 10)) == band:
                n += 1
                correct += fc == outcome
        return {"n": n, "correct": correct, "band": band}

    def feed_watch(self, ts):
        """DATA STALE / DATA RECOVERED notices (once per outage) for the live market."""
        if self.market is None or self.last_ok <= 0 or ts >= self.market["closes"]:
            return
        gap = ts - self.last_ok
        if gap > STALE_S and self.stale_since is None:
            self.stale_since = self.last_ok
            self.notify(ts, "DATA_STALE", f"STALE|{int(self.last_ok)}", notify.feed_notice(
                "DATA STALE", f"No fresh Kalshi/Coinbase quote for {gap:.0f} s on {self.market['ticker']}."))
        elif gap <= STALE_S and self.stale_since is not None:
            self.notify(ts, "DATA_RECOVERED", f"RECOVERED|{int(self.stale_since)}", notify.feed_notice(
                "DATA RECOVERED", f"Fresh quotes again after {ts - self.stale_since:.0f} s."))
            self.stale_since = None

    # ---------------------------------------------------------------- YOUR REAL positions (auto-synced)
    def load_account(self, ts, home=None):
        """Read the read-only syncer's state file (it contains no credentials)."""
        path = Path(home or HOME) / ACCOUNT_STATE
        try:
            mtime = path.stat().st_mtime
        except OSError:
            self.account = {"health": "NOT_INSTALLED", "open": [], "closed": [],
                            "reason": "read-only account sync not running (no state file)"}
            return self.account
        if mtime != self.account_mtime:
            try:
                snapshot = json.loads(path.read_text())
                if not isinstance(snapshot, dict) or isinstance(snapshot.get("updated_at"), bool):
                    raise ValueError("invalid account snapshot")
                updated = float(snapshot["updated_at"])
                if not math.isfinite(updated):
                    raise ValueError("invalid account snapshot time")
                self.account = dict(snapshot, updated_at=updated)
                self.account_mtime = mtime
            except (OSError, KeyError, TypeError, ValueError):
                return dict(self.account, health="SERVICE DOWN", reason="account snapshot unreadable")
        # The heartbeat proves the account service is alive; it does not prove the account data is current.
        if not -ACCOUNT_CLOCK_SKEW_S <= ts - self.account.get("updated_at", 0) <= ACCOUNT_SERVICE_DOWN_S:
            return dict(self.account, health="SERVICE DOWN", reason="account service heartbeat lost")
        ok = self.account.get("last_ok") or {}
        if self.account.get("health") == "CONNECTED" and any(
                not isinstance(ok.get(k), (int, float))
                or not -ACCOUNT_CLOCK_SKEW_S <= ts - ok[k] <= ACCOUNT_DATA_STALE_S for k in ("fills", "positions")):
            return dict(self.account, health="ACCOUNT DATA STALE", reason="fills/positions not read recently")
        return self.account

    def real_limits(self, home=None):
        cfg = dict(REAL_DEFAULTS)
        try:
            raw = json.loads((Path(home or HOME) / "account.json").read_text())
            for k in cfg:
                v = sc.num(raw.get(k), 0.0, 1.0)
                if v is not None:
                    cfg[k] = v
        except (OSError, ValueError, AttributeError):
            pass
        return cfg

    def assess_real(self, c, ts, limits, health):
        """CONFIRMED account facts + live executable bid -> estimate + state. Hard limits (risk, time, stale data,
        account mismatch) always outrank the experimental model; nothing is fabricated when data is missing."""
        qty, avg, fees, side = c["qty"], c["avg_entry"], c.get("open_entry_fees") or 0.0, c["side"]
        target, stop = limits["target"], limits["risk_limit"]
        closes = c.get("market_closes_at")
        out = dict(c, bid=None, bid_size=None, net_est=None, full_size_bid=None, quote_at=None, fair=None,
                   seconds_left=None if closes is None else max(0, int(closes - ts)),
                   target_net=round(target * qty, 4), risk_net=round(-stop * qty, 4))
        m = self.market
        if str(c.get("reconciliation", "")).startswith("MISMATCH"):
            return dict(out, state="CHECK POSITION", level="risk",
                        reason="account position and fills disagree: " + c["reconciliation"] + "; no assessment")
        if m is None or c["ticker"] != m["ticker"] or not self.rows or ts >= m["closes"]:
            if closes is not None and ts >= closes:
                return dict(out, state="AWAITING SETTLEMENT", reason="market closed; result pending", level="info")
            return dict(out, state="UNKNOWN", reason="not the market being monitored", level="stale")
        t = ts - m["opens"]
        out["seconds_left"] = max(0, int(m["closes"] - ts))
        if health != "CONNECTED":
            return dict(out, state="DATA STALE", reason=f"account sync {health}", level="stale")
        if c.get("reconciliation") != "RECONCILED":
            return dict(out, state="UNKNOWN", reason="awaiting reconciled account position", level="stale")
        if not self.usable_quote(t):
            return dict(out, state="DATA STALE", reason="no fresh Kalshi quote (> 10 s)", level="stale")
        last = self.rows[-1]
        bid, bsz = last[sc.SIDES[side][2]], last[sc.SIDES[side][3]]
        out.update(bid=bid, bid_size=bsz, quote_at=iso(m["opens"] + last["quote_t"]))
        if bid is None or not 0 < bid < 1 or bsz is None or bsz < qty:
            return dict(out, state="NO BID", reason="no executable bid for the full position; value UNKNOWN",
                        level="stale", full_size_bid=False)
        net = round(qty * (bid - avg) - fees - sc.fee(bid, qty), 4)
        out.update(net_est=net, full_size_bid=bsz >= qty)
        left = m["closes"] - ts
        f = self.features(t, side)
        fair = None if f is None else f.get("fair")
        out["fair"] = fair
        if net <= -stop * qty + 1e-9:
            state, reason, level = "EXIT WATCH", "hard risk limit reached", "risk"
        elif t >= sc.LAST_EXIT_S:
            state, reason, level = "EXIT WATCH", "market closes in under 30 s", "risk"
        elif net >= target * qty - 1e-9:
            state, reason, level = "EXIT WATCH", "target reached", "exit"
        elif left <= 90:
            state, reason, level = "TIME RUNNING OUT", f"closes in {int(left)} s", "risk"
        elif net <= -(stop - RISK_WARN_MARGIN) * qty + 1e-9:
            state, reason, level = "RISK LIMIT APPROACHING", "near the risk limit", "risk"
        elif net < 0 and fair is not None and fair < bid - 0.05:
            state, reason, level = "EXIT WATCH", "experimental model: fair value > 5c below bid", "exit"
        else:
            state, reason, level = "HOLD", "within limits (experimental)", "hold"
        return dict(out, state=state, reason=reason, level=level)

    def real_positions(self, ts, home=None):
        acct = self.load_account(ts, home)
        limits = self.real_limits(home)
        health = acct.get("health")
        self.account_heartbeat_watch(ts, health, bool(acct.get("open")))
        views = []
        for c in acct.get("open") or []:
            try:
                v = self.assess_real(c, ts, limits, health)
            except Exception as exc:  # noqa: BLE001 - one bad record never stops the paper books
                self.errors = (self.errors + [f"{iso(ts)} real account record unavailable: {type(exc).__name__}"])[-5:]
                continue
            views.append(v)
            self.real_notify(v, ts)
        keep = ("status", "reason", "policy", "last_ok", "updated_at", "realized_today", "detect_latency_s",
                "errors", "quarantined", "poll_s")
        return {"health": health, **{k: acct.get(k) for k in keep}, "limits": limits, "positions": views,
                "closed": (acct.get("closed") or [])[-10:]}

    def account_heartbeat_watch(self, ts, health, has_positions):
        """The account service sends its own (debounced) outage/recovery notices while it is alive. If its heartbeat
        is lost while positions are held, it cannot; the engine sends ONE notice per outage and ONE recovery."""
        down = health == "SERVICE DOWN" and (has_positions or self.acct_hb_alerted)
        if down:
            self.acct_hb_up = None
            self.acct_hb_down = self.acct_hb_down if self.acct_hb_down is not None else ts
            if not self.acct_hb_alerted and ts - self.acct_hb_down >= ACCOUNT_SERVICE_DOWN_S:
                self.acct_hb_alerted = True
                self.notify(ts, "ACCOUNT_SYNC", f"ACCOUNT_HEARTBEAT_LOST|{int(self.acct_hb_down)}",
                            "⚠️ ACCOUNT SYNC DOWN\nPositions unverified: account service not responding. "
                            "One notice per outage.", ticker=None, expires_at=None)
        else:
            self.acct_hb_down = None
            if self.acct_hb_alerted:
                self.acct_hb_up = self.acct_hb_up if self.acct_hb_up is not None else ts
                if ts - self.acct_hb_up >= 10.0:
                    self.acct_hb_alerted = False
                    self.notify(ts, "ACCOUNT_SYNC", f"ACCOUNT_HEARTBEAT_BACK|{int(ts)}",
                                "✅ ACCOUNT SYNC RECOVERED\nRead-only account service responding again.",
                                ticker=None, expires_at=None)

    def real_closing_notify(self, v, ts):
        """Closing-time warnings for ANY open confirmed position, independent of its other states (no full-size bid,
        an already-sent risk limit, stale quote): once at <= 90 s and once at <= 30 s before close (2026-12-02 gap)."""
        left = v.get("seconds_left")
        if left is None or not 0 < left <= 90 or not v.get("qty"):
            return
        stage = 30 if left <= 30 else 90
        self.notify(ts, "REAL_TIME", f"RCLOSE{stage}|{v['cycle_id']}", notify.real_closing(v, left, ts),
                    book="account", ticker=v["ticker"], position_id=v["cycle_id"], expires_at=ts + 10)

    def real_notify(self, v, ts):
        """Alerts for YOUR confirmed position: each (position, state, quantity) at most once; HOLD only on a state
        change (in profit / below entry), first >= 30 s after the first fill, then at most every 180 s."""
        cid, qty, state = v["cycle_id"], v["qty"], v["state"]
        kw = {"book": "account", "ticker": v["ticker"], "position_id": cid}
        if state not in ("CHECK POSITION", "AWAITING SETTLEMENT", "UNKNOWN"):
            self.real_closing_notify(v, ts)
        if v.get("quote_at") and state not in ("DATA STALE", "NO BID"):
            kw["expires_at"] = datetime.fromisoformat(v["quote_at"]).timestamp() + sc.MAX_QUOTE_AGE_S
        if state == "DATA STALE" and str(v.get("reason", "")).startswith("account sync"):
            return               # account outage: one debounced ACCOUNT_SYNC notice covers it (dashboard shows it)
        if self.started_at is None:
            self.started_at = ts
        if state in ("DATA STALE", "NO BID"):
            self.real_priced.pop(cid, None)
            if ts - self.started_at < STARTUP_GRACE_S:
                return               # a restart's first seconds: no fresh quote yet is not a market data problem
            if (v["seconds_left"] and cid not in self.real_stale
                    and ts - self.real_stale_last.get(cid, -1e9) >= REAL_STALE_MIN_GAP_S):
                self.real_stale[cid] = int(ts)
                self.real_stale_last[cid] = ts
                # no quote-bound expiry: this warning exists BECAUSE the quote is stale (age limit and market-close
                # checks still apply in the delivery policy)
                self.notify(ts, "REAL_STALE", f"RSTALE|{cid}|{int(ts)}", notify.real_position(v),
                            **dict(kw, expires_at=None))
            return
        # hysteresis: a stale episode ends only after REAL_STALE_REARM_S of continuous valid pricing
        if ts - self.real_priced.setdefault(cid, ts) >= REAL_STALE_REARM_S:
            self.real_stale.pop(cid, None)
        if state == "EXIT WATCH":
            # hard limits (risk limit, < 30 s to close) are safety alerts; profit-target / model exits are research
            # advice (REAL_EXIT: dashboard-only until validated and activated by the owner)
            if v.get("level") == "risk" and "risk" not in v["reason"]:
                return                    # under 30 s to close: covered by the closing-time warning above
            kind = "REAL_RISK" if v.get("level") == "risk" else "REAL_EXIT"
            self.notify(ts, kind, f"REXIT|{cid}|{v['reason'].split(';')[0]}|{qty:g}",
                        notify.real_position(v), **kw)
        elif state == "CHECK POSITION":
            # A reconciliation problem in a market that has already closed is a historical-import issue, not a live
            # risk: dashboard only. Only a still-open market's disagreement reaches Telegram (2026-12-01 flood fix).
            closes = v.get("market_closes_at") or market_close_ts(v["ticker"])
            if closes is not None and ts < closes:
                self.notify(ts, "REAL_RISK", f"RRISK|{cid}|{state}|{qty:g}", notify.real_position(v), **kw)
        elif state == "RISK LIMIT APPROACHING":
            self.notify(ts, "REAL_RISK", f"RRISK|{cid}|{state}|{qty:g}", notify.real_position(v), **kw)
        elif state == "TIME RUNNING OUT":
            pass                          # covered by the closing-time warning above
        elif state == "HOLD" and v["net_est"] is not None:
            bucket = "IN PROFIT" if v["net_est"] > 0 else "BELOW ENTRY"
            prev = self.real_hold.get(cid)
            if ts - float(v.get("opened_at") or ts) < HOLD_NOTICE_FIRST_S or (
                    prev and (prev[0] == bucket or ts - prev[1] < HOLD_NOTICE_MIN_S)):
                return
            self.real_hold[cid] = (bucket, ts)
            self.notify(ts, "REAL_HOLD", f"RHOLD|{cid}|{bucket}|{int(ts)}", notify.real_position(v), **kw)

    def preview(self, ts, text, dedupe=None):
        if dedupe is not None:
            if dedupe in getattr(self, "_seen", set()):
                return
            self.__dict__.setdefault("_seen", set()).add(dedupe)
        self.previews.append({"at": iso(ts), "text": text})
        self.previews = self.previews[-30:]
        self.ledger.add(ts, "TELEGRAM_PREVIEW_NOT_SENT", "system", self.market["ticker"] if self.market else None,
                        text=text)

    # ---------------------------------------------------------------- manual positions
    def manual_confirmation(self, kind, data):
        token = data.get("confirmation_id")
        if token is None:
            return {}, None
        if not isinstance(token, str) or len(token) != 36:
            raise ValueError("confirmation_id must be a UUID")
        try:
            token = str(UUID(token))
        except ValueError:
            raise ValueError("confirmation_id must be a UUID") from None
        payload = {key: value for key, value in data.items() if key != "confirmation_id"}
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()
        with self.ledger.lock:
            row = self.ledger.db.execute(
                "SELECT id,net,detail FROM events WHERE kind=? AND "
                "CASE WHEN json_valid(detail) THEN json_extract(detail,'$.confirmation_id') END=? ORDER BY id LIMIT 1",
                (kind, token),
            ).fetchone()
        if row is not None and json.loads(row[2]).get("confirmation_fingerprint") != fingerprint:
            raise ValueError("confirmation_id already used for a different fill")
        return {"confirmation_id": token, "confirmation_fingerprint": fingerprint}, row

    def manual_buy(self, data, ts):
        confirmation, recorded = self.manual_confirmation("MANUAL_BUY_CONFIRMED", data)
        if recorded is not None:
            return recorded[0]
        side = data.get("side")
        price, qty = data.get("price"), data.get("qty")
        if side not in ("UP", "DOWN") or type(price) not in (int, float) or not 0 < price < 1 \
                or type(qty) not in (int, float) or not 0 < qty <= 10000 or self.market is None:
            raise ValueError("need side UP/DOWN, price in (0,1) dollars, qty > 0, and a live market")
        ticker = data.get("ticker") or self.market["ticker"]
        if ticker != self.market["ticker"] or not self.market["opens"] <= ts < self.market["closes"]:
            raise ValueError("ticker is not the live market")
        filled_at = ts
        if data.get("filled_at") not in (None, ""):
            raw = str(data["filled_at"]).strip()
            try:
                if "T" in raw or "-" in raw:
                    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if parsed.utcoffset() is None:
                        raise ValueError("ISO-8601 fill time needs a UTC offset")
                    filled_at = parsed.timestamp()
                else:
                    hms = [int(x) for x in raw.split(":")]
                    if len(hms) not in (2, 3):
                        raise ValueError("invalid UTC time")
                    day = datetime.fromtimestamp(ts, timezone.utc).replace(hour=hms[0], minute=hms[1],
                                                                           second=hms[2] if len(hms) > 2 else 0,
                                                                           microsecond=0)
                    filled_at = day.timestamp()
            except (ValueError, IndexError, TypeError):
                raise ValueError("fill time must be HH:MM[:SS] UTC or ISO-8601")
            if not self.market["opens"] <= filled_at <= ts:
                raise ValueError("fill time must be inside the live market and not in the future")
        stop = sc.num(data.get("risk_limit", 0.10), 0, 1)
        target = sc.num(data.get("target", 0.05), 0, 1)
        if stop is None or target is None:
            raise ValueError("risk_limit and target must be finite dollar amounts between 0 and 1")
        pid = self.ledger.add(ts, "MANUAL_BUY_CONFIRMED", "manual", ticker, side, qty, price, sc.fee(price, qty),
                              note="recorded from your confirmation; no order was placed by this system",
                              risk_limit=stop, target=target, opened_t=filled_at - self.market["opens"],
                              filled_at=iso(filled_at), recorded_at=iso(ts), **confirmation)
        t = filled_at - self.market["opens"]
        self.positions[pid] = Position(pid, "manual", ticker, side, float(price), float(qty), t, filled_at,
                                       ("grid", target, stop, 900), manual=True)
        return pid

    def manual_sell(self, data, ts):
        confirmation, recorded = self.manual_confirmation("MANUAL_SELL_CONFIRMED", data)
        if recorded is not None:
            return recorded[1]
        pid, price = data.get("id"), data.get("price")
        pos = self.positions.get(pid)
        if (pos is None or not pos.manual or ts < pos.opened_ts
                or type(price) not in (int, float) or not 0 <= price <= 1):
            raise ValueError("unknown manual position id or bad price")
        net = sc.exit_net(price, pos.entry, 1.0, pos.qty)
        self.ledger.add(ts, "MANUAL_SELL_CONFIRMED", "manual", pos.ticker, pos.side, pos.qty, price,
                        sc.fee(price, pos.qty), net, entry=pos.entry, actual_filled=True, position_id=pid,
                        hold_s=ts - pos.opened_ts, **confirmation)
        self.positions.pop(pid, None)
        self.invalidate_position_notices(pos)
        return net


def sc_score(book, f):
    return {"S1_DV_EDGE": f.get("edge"), "S2_MOMENTUM_LAG": f.get("ret30"),
            "S3_CHEAP_REVERSAL": f.get("ret15")}.get(book) or 0.0


def price_band(p):
    for lo, hi in ((0, .10), (.10, .30), (.30, .50), (.50, .70), (.70, .90), (.90, 1.01)):
        if lo <= p < hi:
            return f"{round(lo * 100)}-{round(min(hi, 1) * 100)}c"
    return "other"


def _ledger_cache(ledger, name):
    """Per-ledger-object cache of parsed append-only event rows (events are never updated or deleted)."""
    caches = getattr(ledger, "_parsed_cache", None)
    if caches is None:
        caches = {}
        try:
            ledger._parsed_cache = caches
        except AttributeError:                      # objects without attribute support: no caching
            return {"last_id": 0}
    return caches.setdefault(name, {"last_id": 0})


TP_METRICS_EVERY_S = 600.0   # SCALP2-P research scoring (dashboard panel): recomputed at most every 10 minutes
CACHE_CHUNK = 5000           # rows per read while filling a cache (bounded GIL hold and memory peak)
CACHE_CHUNK_PAUSE_S = 0.2    # pause between chunks so the quote loop keeps running during the first fill
_PERF_KEYS = ("version", "spike", "reason", "target_net", "entry", "position_id", "concurrent_at_entry", "hold_s",
              "worst", "books", "decided_t", "fill_delay")


def _new_rows(ledger, cache, sql_kinds, columns):
    """Append-only rows with id > cache['last_id'], read in bounded chunks (the first fill reads all history).
    High-water cursor (Copilot 18e48f2 idea, adapted to chunks): MAX(id) is read FIRST from a committed snapshot and
    every chunk is bounded by it, so the cursor can then skip past other kinds' rows without ever skipping an
    unread row of these kinds (ids <= high water are all committed; later rows have larger ids)."""
    out = []
    with ledger.lock:
        high = ledger.db.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    while True:
        with ledger.lock:
            chunk = ledger.db.execute(
                f"SELECT {columns} FROM events WHERE id>? AND id<=? AND kind IN ({sql_kinds}) ORDER BY id LIMIT ?",
                (cache["last_id"], high, CACHE_CHUNK)).fetchall()
        out.extend(chunk)
        if chunk:
            cache["last_id"] = chunk[-1][0]
        if len(chunk) < CACHE_CHUNK:
            cache["last_id"] = max(cache["last_id"], high)
            return out
        time.sleep(CACHE_CHUNK_PAUSE_S)


def _pick(d, keys):
    return {k: d[k] for k in keys if k in d}


def _horizons(v):
    return {h: v[h] for h in TP_HORIZONS if h in v} if isinstance(v, dict) else None


def tp_metrics(ledger):
    """SCALP2-P accuracy on labelled (filled, fully resolved) predictions; all other predictions counted.

    Rows are parsed once and cached on the ledger object: re-parsing every row each minute took ~22 s of a ~32 s
    performance() call on the one-core server and stalled the quote loop (FEED DOWN notices, 2026-12-05)."""
    cache = _ledger_cache(ledger, "tp")
    if "preds" not in cache:
        cache["preds"], cache["outcome_rows"] = {}, []
    new = _new_rows(ledger, cache, "'TARGET_PREDICTION','TARGET_PREDICTION_OUTCOME'", "id,kind,ticker,side,detail")
    for k, (i, kind, ticker, side, d) in enumerate(new):
        if k % 2000 == 1999:
            time.sleep(0.005)                       # first fill parses the whole history: let the quote loop run
        d = json.loads(d or "{}")
        if kind == "TARGET_PREDICTION":            # only the fields scored below are kept (memory/swap)
            cache["preds"][i] = (ticker, side, {"label_version": d.get("label_version"), "p": _horizons(d.get("p")),
                                                 "train_base_rate": _horizons(d.get("train_base_rate"))})
        else:
            o = _pick(d, ("prediction_id", "label_version", "status", "filled"))
            o["hits"] = _horizons(d.get("hits"))
            cache["outcome_rows"].append((ticker, side, o))
    cache["dirty"] = cache.get("dirty", False) or bool(new)
    if "result" in cache and (not cache["dirty"] or now_ts() - cache.get("computed", 0) < TP_METRICS_EVERY_S):
        return copy.deepcopy(cache["result"])      # research panel: unchanged or recomputed at most every 10 min
    all_preds, rows = cache["preds"], cache["outcome_rows"]
    version = TP_LABEL_VERSION if any(p.get("label_version") == TP_LABEL_VERSION for _, _, p in all_preds.values()) else None
    preds = {i: r for i, r in all_preds.items() if r[2].get("label_version") == version}
    outcomes, duplicates = {}, 0
    for ticker, side, o in rows:
        pid = o.get("prediction_id")
        if type(pid) is not int or pid not in preds or preds[pid][:2] != (ticker, side) or o.get("label_version") != version:
            continue
        if pid in outcomes:
            duplicates += 1
            continue
        outcomes[pid] = o
    outs = outcomes.values()
    status = {}
    res = {"predictions": len(preds), "awaiting_label": len(preds) - len(outs), "by_status": status, "horizons": {},
           "label_version": version or "legacy-trigger", "other_label_version_predictions": len(all_preds) - len(preds),
           "duplicate_outcomes": duplicates}
    for o in outs:
        status[o.get("status")] = status.get(o.get("status"), 0) + 1
    for h in TP_HORIZONS:
        pairs = []
        for o in outs:
            pr = preds[o["prediction_id"]][2]
            hit = (o.get("hits") or {}).get(h)
            probability = sc.num((pr.get("p") or {}).get(h), 0, 1)
            if o.get("status") in ("labelled", "unscored_exit") and o.get("filled") is True and type(hit) is bool and probability is not None:
                base = sc.num((pr.get("train_base_rate") or {}).get(h), 0, 1)
                pairs.append((probability, int(hit), base))
        n = len(pairs)
        if not n:
            res["horizons"][h] = {"labelled": 0}
            continue
        pos = sum(y for _, y, _ in pairs)
        brier = sum((p_ - y) ** 2 for p_, y, _ in pairs) / n
        base = [b for *_, b in pairs if b is not None]
        brier_base = (sum((b - y) ** 2 for _, y, b in pairs if b is not None) / len(base)) if base else None
        ranked = sorted(pairs, key=lambda x: x[0])
        cuts = [ranked[n * i // 10][0] for i in range(1, 10)]
        bins = {}
        for probability, hit, _ in ranked:
            acc = bins.setdefault(bisect_left(cuts, probability), [0, 0.0, 0])
            acc[0] += 1
            acc[1] += probability
            acc[2] += hit
        calibration = [{"n": count, "mean_probability": p / count, "observed_hit_rate": y / count}
                       for count, p, y in bins.values()]
        auc = None
        if 0 < pos < n:
            rank_sum, i = 0.0, 0
            while i < n:                                   # average ranks for ties
                j = i
                while j + 1 < n and ranked[j + 1][0] == ranked[i][0]:
                    j += 1
                avg = (i + j) / 2 + 1
                rank_sum += avg * sum(ranked[k][1] for k in range(i, j + 1))
                i = j + 1
            auc = (rank_sum - pos * (pos + 1) / 2) / (pos * (n - pos))
        res["horizons"][h] = {"labelled": n, "observed_hit_rate": pos / n,
                              "mean_predicted": sum(p_ for p_, _, _ in pairs) / n, "brier": brier,
                              "brier_train_base_rate": brier_base, "auc": auc,
                              "calibration_deciles": calibration, "meets_study_minimum": n >= 2000}
    res["computed_at"] = iso(now_ts())
    cache["result"], cache["computed"], cache["dirty"] = copy.deepcopy(res), now_ts(), False
    return res


ORDERBOOK_LATEST = HOME.parent / "orderbook_latest.json"   # written every second by the read-only collector
FLIP_MONITOR_S = 120.0


def market_intel(now, path=None):
    """Engine B live view from the collector's per-second snapshot: walls (displayed resting size) are kept apart
    from executed aggressor volume. Read-only, ~10 KB per second; UNAVAILABLE rather than guessed."""
    try:
        snap = json.loads(Path(path or ORDERBOOK_LATEST).read_text())
        age = now - float(snap["generated_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "UNAVAILABLE", "venues": {}}
    venues = {}
    for key, v in (snap.get("venues") or {}).items():
        if not isinstance(v, dict):
            continue
        walls = [w for w in (v.get("walls") or []) if isinstance(w, dict)]
        def biggest(side):
            w = max((w for w in walls if w.get("side") == side), key=lambda w: w.get("size_btc") or 0, default=None)
            return None if w is None else {"size_btc": w.get("size_btc"), "price": w.get("price")}
        flow = {}
        for win in ("60s", "300s"):
            x = (v.get("trades") or {}).get(win) or {}
            b, s = x.get("buy_btc"), x.get("sell_btc")
            ok = isinstance(b, (int, float)) and isinstance(s, (int, float)) and b + s > 0
            flow[win] = {"buy_btc": b, "sell_btc": s, "covered_s": x.get("covered_s"),
                         "one_sided": round((b - s) / (b + s), 4) if ok else None}
        venues[key] = {"status": v.get("status"), "age_s": v.get("age_s"), "mid": v.get("mid"),
                       "best_bid": v.get("best_bid"), "best_ask": v.get("best_ask"),
                       "bid_wall": biggest("bid"), "ask_wall": biggest("ask"), "cvd_btc": v.get("cvd_btc"),
                       "executed": flow}
    fresh = 0 <= age <= 5 and all(x.get("status") == "LIVE" for x in venues.values()) and bool(venues)
    return {"status": "LIVE" if fresh else "STALE", "snapshot_age_s": round(age, 2), "venues": venues}


def flip_monitor(engine, now):
    """Engine K shadow view for the final 120 s: trailing contract, its executable ask and size, and the
    Kalshi-implied flip probability (trailing mid; a market price, NOT an AI forecast). No alerts are sent:
    FLIP1-K found Kalshi's own price better calibrated than the FLIP-G research model."""
    m = engine.market
    if m is None or not engine.rows or now >= m["closes"]:
        return None
    left = m["closes"] - now
    if left > FLIP_MONITOR_S:
        return {"active": False, "seconds_left": int(left)}
    t = now - m["opens"]
    if not engine.usable_quote(t):
        return {"active": True, "seconds_left": int(left), "status": "DATA STALE"}
    r = engine.rows[-1]
    ub, ua, db, da = r["ub"], r["ua"], r["db"], r["da"]
    if None in (ub, ua, db, da):
        return {"active": True, "seconds_left": int(left), "status": "NO TWO-SIDED QUOTE"}
    up_mid, down_mid = (ub + ua) / 2, (db + da) / 2
    trailing = "UP" if up_mid < down_mid else "DOWN"
    ask, size = (ua, r["uas"]) if trailing == "UP" else (da, r["das"])
    return {"active": True, "seconds_left": int(left), "status": "SHADOW", "leader": "DOWN" if trailing == "UP" else "UP",
            "trailing": trailing, "trailing_ask": ask, "trailing_ask_size": size,
            "kalshi_implied_flip": round(up_mid if trailing == "UP" else down_mid, 4),
            "label": "Kalshi-implied flip probability (market price, not an AI forecast); shadow only"}


def performance(ledger):
    # append-only event rows are fetched and JSON-parsed once (cached on the ledger object), then re-scored in
    # (ts, id) order each call: identical output, without re-reading the whole history every minute
    cache = _ledger_cache(ledger, "perf")
    if "rows" not in cache:
        cache["rows"], cache["excluded"], cache["fills"] = [], set(), {}
    new = _new_rows(ledger, cache, "'PAPER_SIGNAL','PAPER_FILL','PAPER_MISSED','PAPER_EXIT','PAPER_SETTLED',"
                    "'MANUAL_SELL_CONFIRMED','SIGNAL_OUTCOME','DATA_DEFECT'", "id, ts, kind, book, net, detail, ticker, side")
    with ledger.lock:
        f5 = ledger.db.execute("SELECT ticker, ts, forecast, outcome, p_up_kalshi, p_up_fair, up_bid, up_ask, "
                               "detail FROM final5").fetchall()
        conflicts = {ticker for (ticker,) in ledger.db.execute("SELECT ticker FROM final5_outcome_conflicts")}
    for k, (i, ts_, kind, book, net, detail, ticker, side) in enumerate(new):
        if k % 2000 == 1999:
            time.sleep(0.005)                       # first fill parses the whole history: let the quote loop run
        d = _pick(json.loads(detail or "{}"), _PERF_KEYS)     # only the fields scored below (memory/swap)
        if kind == "DATA_DEFECT":
            cache["excluded"] |= {(b, ticker) for b in d.get("books", [])}
        else:
            if kind == "PAPER_FILL":
                cache["fills"][i] = (side, d)
            cache["rows"].append((ts_, i, kind, book, net, d, ticker))
    if new:
        cache["rows"].sort(key=lambda r: (r[0], r[1]))
    excluded, fills = cache["excluded"], cache["fills"]
    out = {}
    ov = {"cum": 0.0, "peak": 0.0, "dd": 0.0}       # chronological drawdown over the current-version rule books
    rows = [r for r in cache["rows"] if (r[3], r[6]) not in excluded]
    for _ts, _id, kind, book, net, parsed, _ in rows:
        ver = parsed.get("version", LEGACY_VERSION) if book != "manual" else STRATEGY_VERSION
        book = book if ver == STRATEGY_VERSION else f"{book} [old {ver}]"
        b = out.setdefault(book, {"signals": 0, "spike_scored": 0, "spikes": 0, "filled": 0, "missed": 0,
                                  "closed": 0, "wins": 0, "net": 0.0,
                                  "win_sum": 0.0, "loss_sum": 0.0, "hold_sum": 0.0, "dips": 0, "dip_recovered": 0,
                                  "target_hit_sample": 0, "target_hits": 0,
                                  "peak": 0.0, "max_dd": 0.0, "cum": 0.0})
        if kind == "SIGNAL_OUTCOME":
            sp = parsed.get("spike")
            if sp is None:
                b["spike_unscored"] = b.get("spike_unscored", 0) + 1
            else:
                b["spike_scored"] = b.get("spike_scored", 0) + 1
                b["spikes"] = b.get("spikes", 0) + bool(sp)
        elif kind == "PAPER_SIGNAL":
            b["signals"] += 1
        elif kind == "PAPER_FILL":
            b["filled"] += 1
        elif kind == "PAPER_MISSED":
            b["missed"] += 1
        elif net is not None:
            d = parsed
            reason = d.get("reason") or kind
            b.setdefault("exit_reasons", {})[reason] = b.setdefault("exit_reasons", {}).get(reason, 0) + 1
            target = sc.num(d.get("target_net"), 0)
            if kind == "PAPER_EXIT" and target is not None:
                b["target_hit_sample"] += 1
                b["target_hits"] += net >= target - 1e-9
            if d.get("entry") is not None:
                band = price_band(d["entry"])
                bb = b.setdefault("by_entry_band", {}).setdefault(band, {"closed": 0, "wins": 0, "net": 0.0})
                bb["closed"] += 1
                bb["wins"] += net > 0
                bb["net"] = round(bb["net"] + net, 4)
            b["closed"] += 1
            b["net"] += net
            b["_streak"] = b.get("_streak", 0) + 1 if net <= 0 else 0
            b["longest_losing_streak"] = max(b.get("longest_losing_streak", 0), b["_streak"])
            fd = fills.get(d.get("position_id"))
            if fd:
                side_, fdd = fd
                opened = (fdd.get("decided_t") or 0) + (fdd.get("fill_delay") or 0)
                for key, lab in (("by_side", side_),
                                 ("by_minute", "0-5m" if opened < 300 else "5-10m" if opened < 600 else "10-15m")):
                    g = b.setdefault(key, {}).setdefault(lab, {"closed": 0, "wins": 0, "net": 0.0})
                    g["closed"] += 1
                    g["wins"] += net > 0
                    g["net"] = round(g["net"] + net, 4)
                if d.get("concurrent_at_entry"):
                    g = b.setdefault("opened_while_another_open", {"closed": 0, "wins": 0, "net": 0.0})
                    g["closed"] += 1
                    g["wins"] += net > 0
                    g["net"] = round(g["net"] + net, 4)
            b["wins"] += net > 0
            b["win_sum" if net > 0 else "loss_sum"] += net
            b["hold_sum"] += d.get("hold_s") or 0
            if (d.get("worst") or 0) < -0.03:
                b["dips"] += 1
                b["dip_recovered"] += net > 0
            if book in SIGNAL_BOOKS:
                ov["cum"] += net
                ov["peak"] = max(ov["peak"], ov["cum"])
                ov["dd"] = min(ov["dd"], ov["cum"] - ov["peak"])
            b["cum"] += net
            b["peak"] = max(b["peak"], b["cum"])
            b["max_dd"] = min(b["max_dd"], b["cum"] - b["peak"])
    for b in out.values():
        c = b["closed"]
        b["win_rate"] = b["wins"] / c if c else None
        b["net_per_trade"] = b["net"] / c if c else None
        b["avg_win"] = b["win_sum"] / b["wins"] if b["wins"] else None
        b["avg_loss"] = b["loss_sum"] / (c - b["wins"]) if c - b["wins"] else None
        b["avg_hold_s"] = b["hold_sum"] / c if c else None
        b["fill_rate"] = b["filled"] / (b["filled"] + b["missed"]) if b["filled"] + b["missed"] else None
        n_target = b["target_hit_sample"]
        b["target_hit_rate"] = b["target_hits"] / n_target if n_target else None
        b["spike_accuracy"] = b["spikes"] / b["spike_scored"] if b.get("spike_scored") else None
        for k in ("win_sum", "loss_sum", "hold_sum", "cum", "peak", "_streak"):
            b.pop(k, None)
    rule = [v for k, v in out.items() if k in SIGNAL_BOOKS]
    tot_c = sum(v["closed"] for v in rule)
    overall = {"completed": tot_c, "net": round(sum(v["net"] for v in rule), 4),
               "win_rate": (sum(v["wins"] for v in rule) / tot_c) if tot_c else None, "max_dd": round(ov["dd"], 4)}
    ctl = out.get("S0_CONTROL", {})
    for name, b in out.items():
        if name in SIGNAL_BOOKS and b.get("net_per_trade") is not None and ctl.get("net_per_trade") is not None:
            b["net_per_trade_vs_control"] = b["net_per_trade"] - ctl["net_per_trade"]
        if name in SIGNAL_BOOKS and b.get("spike_accuracy") is not None and ctl.get("spike_accuracy") is not None:
            b["spike_accuracy_vs_control"] = b["spike_accuracy"] - ctl["spike_accuracy"]
    out_f5 = final5_metrics(f5, conflicts=conflicts)
    theoretical = {name: {key: result.get(key, 0) for key in
                          ("signals", "spike_scored", "spikes", "spike_unscored")}
                   for name, result in out.items() if name != "manual"}
    return {"books": out, "final5": out_f5, "overall_rule_books": overall,
            "target_hit_prediction": tp_metrics(ledger),
            "scoreboards": {"theoretical_spikes": theoretical,
                            "paper": {name: result for name, result in out.items() if name != "manual"},
                            "manual_confirmed": out.get("manual")},
            "excluded_for_data_defects": sorted(f"{b} {t}" for b, t in excluded)}


# BIDSHADOW-2: independently registered shadow study (2026-12-12 00:00Z - 12-14 00:00Z, research only: no alerts, no
# orders, no effect on any signal). The adapter (scalp_bidshadow_study.py) re-verifies the registration digest, clock,
# protected-window inventory, exact code and artifact hashes, and refuses anything else; it records nothing before its
# start. Any failure leaves it disabled; it never disturbs the paper service.
BIDSHADOW2_PLAN = Path(__file__).resolve().parent / "bidshadow2-study-20261212.json"
BIDSHADOW2_SHA = "f758b867d191534f973801134a344cb6af050b7630a298d5a19fc32944aba07e"
BIDSHADOW2_DIR = HOME / "bidshadow2"
BIDSHADOW2_MAX_ERRORS = 5


def start_bidshadow2(plan=BIDSHADOW2_PLAN, sha=BIDSHADOW2_SHA, directory=BIDSHADOW2_DIR, artifact=None):
    """(adapter or None, status text). The adapter imports `scripts.*`, so the code root goes on sys.path (python -P)."""
    try:
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.append(root)
        from scripts import scalp_bidshadow as bid_v1, scalp_bidshadow_study as adapter
        Path(directory).mkdir(mode=0o700, exist_ok=True)
        study = adapter.RegisteredBidShadow(plan, sha, bid_v1.ARTIFACT_PATH if artifact is None else artifact, directory)
        return study, "ARMED"
    except Exception as exc:  # noqa: BLE001 - fail closed: the study simply does not run
        return None, f"DISABLED: {type(exc).__name__}: {exc}"[:200]


def bidshadow2_summary(engine):
    b = getattr(engine, "bidshadow2", None)
    out = {"status": getattr(engine, "bidshadow2_status", "NOT STARTED"), "registry_sha256": BIDSHADOW2_SHA,
           "label": "SHADOW · BIDSHADOW-2 registered study · 120 s executable-bid quantiles · no alerts, no orders"}
    if b is not None:
        rec = b.recorder
        out.update(start=iso(b.start), end=iso(b.end), finished=b.finished,
                   pending=None if rec is None else len(rec.pending))
    return out


def kalshi_mom120(engine, ts):
    """Per contract: executable bid change over the last 120 s in cents (as research_xex k_mom120)."""
    m = engine.market
    if m is None or not engine.rows:
        return {}
    t = ts - m["opens"]
    i, j = sc.last_at_or_before(engine.times, t), sc.last_at_or_before(engine.times, t - 120)
    out = {}
    for side in ("UP", "DOWN"):
        bk = sc.SIDES[side][2]
        b = engine.rows[i][bk] if i >= 0 else None
        pb = engine.rows[j][bk] if j >= 0 else None
        out[side] = None if b is None or pb is None else (b - pb) * 100
    return out


class ReadOnlyLedger:
    """Separate read-only connection for heavy reporting queries (never holds the writer's lock)."""

    def __init__(self, path):
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10, check_same_thread=False)
        self.lock = threading.Lock()


PERF_FIRST_DELAY_S = 240.0   # the first (full-history) report waits until the service is warm (installer soak)


def slow_worker(engine, ledger, horizons_path, period=60.0, poll=5.0, first_delay=PERF_FIRST_DELAY_S):
    """Minute-scale reporting work (official outcomes, leftover settlement, performance, opening alerts, the
    once-per-market horizon scoreboard) OFF the quote loop: on this one-core server it used to stop Kalshi polling for
    11-14 s every minute (58 stale gaps per hour, measured 2026-12-02)."""
    ro, next_perf = None, now_ts() + first_delay
    while True:
        ts = now_ts()
        if ts >= next_perf:
            next_perf = ts + period
            try:
                if ro is None:
                    ro = ReadOnlyLedger(ledger.path)
                outcomes = score_final5(ledger)
                with engine.lock:
                    engine.settle_leftovers(ts, outcomes)
                perf = performance(ro)
                alerts = opening_alerts()
                completed_at = iso(now_ts())       # installer first-report readiness gate (Copilot 18e48f2)
                with engine.lock:
                    engine.state.update(performance=perf, performance_updated_at=completed_at, opening_alerts=alerts)
            except Exception as exc:  # noqa: BLE001
                ro = None
                engine.errors = (engine.errors + [f"{iso(ts)} perf {type(exc).__name__}: {exc}"])[-5:]
        m = engine.market
        if engine.horizons is not None and m and m["opens"] != engine.horizon_scored_at:
            opens = m["opens"]
            try:
                hdb = sqlite3.connect(f"file:{horizons_path}?mode=ro", uri=True, timeout=10)
                try:
                    engine.horizon_scores = horizon_scoreboard(hdb, opens - 86400, opens)
                finally:
                    hdb.close()
            except sqlite3.Error:
                engine.errors = (engine.errors + ["horizon scoreboard unavailable"])[-5:]
                engine.horizon_scores = None
            engine.horizon_scored_at = opens
        time.sleep(poll)


def opening_alerts():
    """Last opening and minute-6 deliveries of the SEPARATE production alert service (read-only)."""
    if not ALERTS.exists():
        return {}
    a = sqlite3.connect(f"file:{ALERTS}?mode=ro", uri=True, timeout=2)
    try:
        return {"opening": a.execute("SELECT ticker, at, status FROM deliveries ORDER BY id DESC LIMIT 1").fetchone(),
                "minute6": a.execute("SELECT ticker, at, status FROM minute6_deliveries ORDER BY id DESC LIMIT 1")
                .fetchone()}
    except sqlite3.Error:
        return {}
    finally:
        a.close()


def final5_metrics(rows, *, conflicts=(), official=None):
    """Separate timing proof, official outcome evidence and matched probability comparisons."""
    result = dict(scored_markets=0, calls=0, correct=0, wait=0, unresolved=0, legacy_unverified=0,
                  excluded_timing=0, invalid_forecast=0, outcome_conflicts=0, brier_sample=0)
    mid_losses, paired = [], []
    for ticker, ts, forecast, cached, mid, fair, bid, ask, detail in rows:
        try:
            evidence = json.loads(detail)
            elapsed = sc.num(evidence.get("t"), 600, 900)
        except (ValueError, TypeError, AttributeError):
            elapsed = None
        if elapsed is None:
            result["excluded_timing"] += 1
            continue
        unavailable = evidence.get("unavailable_at_cutoff") is True
        if not unavailable and elapsed > FINAL5_AT_S + FINAL5_GRACE_S:
            result["excluded_timing"] += 1
            continue
        opened = sc.num(evidence.get("opens_at"), 0)
        now = sc.num(ts, 0)
        close = market_close_ts(ticker)
        if opened is None or close is None:
            result["legacy_unverified"] += 1
            continue
        if now is None or abs(opened + 900 - close) > .001 or abs(now - opened - elapsed) > .001:
            result["excluded_timing"] += 1
            continue
        received = sc.num(evidence.get("quote_received_at"), opened + FINAL5_AT_S, now)
        if not unavailable and (elapsed > FINAL5_AT_S + FINAL5_GRACE_S or received is None):
            result["excluded_timing"] += 1
            continue
        if unavailable and (elapsed <= FINAL5_AT_S + FINAL5_GRACE_S or received is not None or mid is not None):
            result["excluded_timing"] += 1
            continue
        p = sc.num(mid, 0, 1)
        lo, hi = sc.num(bid, 0, 1), sc.num(ask, 0, 1)
        if mid is not None and (p is None or lo is None or hi is None or not 0 <= hi - lo <= FINAL5_MAX_SPREAD
                                or abs(p - (lo + hi) / 2) > 1e-9):
            result["invalid_forecast"] += 1
            continue
        expected = "WAIT" if p is None else "UP" if p >= .55 else "DOWN" if p <= .45 else "WAIT"
        if forecast != expected:
            result["invalid_forecast"] += 1
            continue
        outcome = cached if official is None else official.get(ticker)
        if ticker in conflicts or (cached in ("UP", "DOWN") and outcome in ("UP", "DOWN") and cached != outcome):
            result["outcome_conflicts"] += 1
            continue
        if outcome not in ("UP", "DOWN"):
            result["unresolved"] += 1
            continue
        result["scored_markets"] += 1
        result["wait"] += forecast == "WAIT"
        result["calls"] += forecast != "WAIT"
        result["correct"] += forecast != "WAIT" and forecast == outcome
        if p is not None:
            y = int(outcome == "UP")
            mid_losses.append((p - y) ** 2)
            p_fair = sc.num(fair, 0, 1)
            if p_fair is not None:
                paired.append((p, p_fair, y))
    def avg(xs):
        return sum(xs) / len(xs) if xs else None
    result["accuracy"] = result["correct"] / result["calls"] if result["calls"] else None
    result["brier_sample"] = len(mid_losses)
    result["brier_kalshi"] = avg(mid_losses)
    result["paired"] = {"n": len(paired),
                        "brier_mid": avg([(p - y) ** 2 for p, _, y in paired]),
                        "brier_fair": avg([(p - y) ** 2 for _, p, y in paired]),
                        "mid_accuracy": avg([int((p >= .5) == y) for p, _, y in paired]),
                        "fair_accuracy": avg([int((p >= .5) == y) for _, p, y in paired])}
    return result


def write_entry_quote(ts, market, row, fresh, path=None):
    """Latest executable asks for the sender's BUY re-validation immediately before Telegram delivery (70% max)."""
    q = {"ticker": market["ticker"] if market else None, "written_at": ts, "fresh": bool(fresh and row is not None)}
    qt = row.get("quote_t") if row is not None else None
    q["quote_received_at"] = market["opens"] + qt if market and isinstance(qt, (int, float)) else None   # exchange time
    for side, (ak, asz, _, _) in sc.SIDES.items():
        q[side] = {"ask": row.get(ak), "size": row.get(asz)} if row is not None else {}
    path = Path(path or notify.ENTRY_QUOTE_FILE)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(q))
    os.replace(tmp, path)


def official_outcomes(db, now):
    """Load completed, unconflicted settlements from the local official-result mirror."""
    def seconds(value):
        try:
            dt = datetime.fromisoformat(value)
            return dt.timestamp() if dt.utcoffset() is not None else None
        except (TypeError, ValueError, OverflowError):
            return None

    conflicts = set()
    fields = {name for _, name, *_ in db.execute("PRAGMA table_info(official_outcome_conflicts)")}
    if "seen_at" in fields:
        for ticker, stamp in db.execute("SELECT ticker,seen_at FROM official_outcome_conflicts").fetchall():
            observed = seconds(stamp)
            if observed is None or observed <= now:
                conflicts.add(ticker)
    elif "ticker" in fields:
        conflicts.update(t for (t,) in db.execute("SELECT ticker FROM official_outcome_conflicts").fetchall())
    outcomes = {}
    # fetchall first: sent.sqlite3 is the alert service's rollback-journal DB and an open cursor blocks its writes
    for ticker, opened, outcome, seen in db.execute("SELECT ticker,opens_at,outcome,seen_at FROM outcomes7").fetchall():
        close, start, observed = market_close_ts(ticker), seconds(opened), seconds(seen)
        if (ticker in conflicts or close is None or start is None or observed is None or outcome not in ("UP", "DOWN")
                or abs(start + 900 - close) >= .001 or not close <= observed <= now):
            continue
        if ticker in outcomes and outcomes[ticker] != outcome:
            conflicts.add(ticker)
            outcomes.pop(ticker)
        else:
            outcomes[ticker] = outcome
    return outcomes, conflicts


def score_final5(ledger):
    if not ALERTS.exists():
        return {}
    a = sqlite3.connect(f"file:{ALERTS}?mode=ro", uri=True, timeout=5)
    try:
        outcomes, conflicts = official_outcomes(a, now_ts())
    finally:
        a.close()
    with ledger.lock:
        ledger.db.executemany("INSERT OR IGNORE INTO final5_outcome_conflicts VALUES(?)", ((t,) for t in conflicts))
        pending = [t for (t,) in ledger.db.execute("SELECT ticker FROM final5 WHERE outcome IS NULL")]
        for t in pending:
            if t in outcomes:
                ledger.db.execute("UPDATE final5 SET outcome=? WHERE ticker=?", (outcomes[t], t))
        ledger.db.commit()
    return outcomes


PAGE = (Path(__file__).resolve().parent / "smart_scalp_page.html")


def manual_origin_allowed(origin_header, host_header, proxy_origin=None):
    try:
        origin = urlsplit(origin_header)
        if (origin.scheme not in ("http", "https") or not origin.hostname or origin.username is not None
                or origin.path or origin.query or origin.fragment):
            return False
        # Serve can preserve Host. A host-rewriting proxy needs an explicit public origin.
        if origin.scheme == "https" and origin_header == proxy_origin:
            return True
        local = origin.hostname in ("127.0.0.1", "localhost", "::1")
        return (origin.scheme == "https" or local) and origin.netloc.lower() == host_header.lower()
    except ValueError:
        return False


def serve(engine, ledger):
    proxy_origin = os.environ.get("SCALP_PROXY_ORIGIN")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path in ("/", "/scalp"):
                self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path in ("/api/status", "/scalp/api/status"):
                with engine.lock:
                    body = json.dumps({**engine.state, "served_at": iso(now_ts())}, default=str,
                                      allow_nan=False).encode()
                self.send(200, body)
            else:
                self.send(404, b'{"error":"not found"}')

        def _drain(self):
            # consume a small unread request body before an early refusal: closing a socket with unread data makes
            # the kernel send RST, and the client sees a connection reset instead of the 403/404/415 (flaky CI)
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return
            if 0 < n <= 4096:
                self.rfile.read(n)

        def do_POST(self):
            path = urlsplit(self.path).path
            if path not in ("/api/manual/buy", "/api/manual/sell", "/scalp/api/manual/buy", "/scalp/api/manual/sell")                     or not manual_origin_allowed(self.headers.get("Origin", ""), self.headers.get("Host", ""), proxy_origin)                     or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self._drain()
            if path not in ("/api/manual/buy", "/api/manual/sell", "/scalp/api/manual/buy", "/scalp/api/manual/sell"):
                return self.send(404, b'{"error":"not found"}')
            if not manual_origin_allowed(self.headers.get("Origin", ""), self.headers.get("Host", ""), proxy_origin):
                return self.send(403, b'{"error":"same-origin only"}')
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self.send(415, b'{"error":"json only"}')
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= 4096:
                    raise ValueError("bad size")
                data = json.loads(self.rfile.read(n))
                if not isinstance(data, dict):
                    raise ValueError("manual confirmation must be a JSON object")
                with engine.lock:
                    if path in ("/api/manual/buy", "/scalp/api/manual/buy"):
                        res = {"recorded": True, "id": engine.manual_buy(data, now_ts()), "order_placed": False}
                    else:
                        res = {"recorded": True, "net_after_fees": engine.manual_sell(data, now_ts()),
                               "order_placed": False}
                self.send(200, json.dumps(res).encode())
            except (ValueError, TypeError) as exc:
                self.send(400, json.dumps({"error": str(exc)[:200]}).encode())

    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    try:
        build_commit = (Path(__file__).resolve().parent.parent / "INSTALLED_COMMIT").read_text().strip()
    except OSError:
        build_commit = None
    ledger = Ledger(HOME / "scalp.sqlite3")
    engine = Engine(ledger)
    try:
        engine.horizons = HorizonJournal(HOME / "horizons.sqlite3")
    except sqlite3.Error as exc:
        engine.errors.append(f"horizon journal unavailable: {type(exc).__name__}")
    engine.restore(now_ts())
    try:
        engine.outbox = notify.Outbox(HOME / "notify.sqlite3")
    except Exception as exc:  # noqa: BLE001 - notices are optional; the paper books never depend on them
        engine.errors.append(f"outbox unavailable: {type(exc).__name__}")
    serve(engine, ledger)
    h = Http()
    ledger.add(now_ts(), "START", "system", note="paper/shadow only; no orders; notices queued to the outbox (delivered by the separate sender)",
               scalp2p_model_sha256=engine.tp_sha,
               version=STRATEGY_VERSION, execution_version=EXECUTION_VERSION, strategies=STRATEGIES)
    next_disc, next_slow, ref_cache = 0.0, 0.0, (None, None)
    engine.cb_history = CoinbaseHistory()
    engine.master = MasterShadow()
    engine.bidshadow = BidShadow()
    engine.bidshadow2, engine.bidshadow2_status = start_bidshadow2()
    engine.bidshadow2_errors = 0
    def _delivered(key):
        try:
            r = engine.outbox.db.execute("SELECT status FROM notices WHERE dedup_key=?", (key,)).fetchone()
            return bool(r) and r[0] == "SENT"
        except Exception:  # noqa: BLE001 - unknown delivery -> do not send a SELL
            return False
    # BUY/SELL notices now come ONLY from the target scalper (frozen target-table-v1); the XEX scanners keep running
    # in shadow (ledger, master recorder, research panel) but no longer feed Telegram.
    engine.targets = TargetScalper(ledger, notify=engine.notify,
                                   delivered=_delivered if engine.outbox is not None else None)
    try:
        engine.targets.restore()
    except sqlite3.Error:
        pass
    threading.Thread(target=slow_worker, args=(engine, ledger, HOME / "horizons.sqlite3"), name="slow-work",
                     daemon=True).start()
    while True:
        ts = now_ts()
        telegram_config = notify.load_config(HOME / "telegram.json")
        engine.live_enabled = telegram_config.get("delivery_mode") == notify.LIVE_MODE
        try:
            if engine.market is None or ts >= engine.market["closes"] or ts >= next_disc:
                if engine.market is None or ts >= engine.market["closes"]:
                    m = discover(h, ts)
                    if m and (engine.market is None or m["ticker"] != engine.market["ticker"]):
                        with engine.lock:
                            engine.new_market(m, ts)
                    next_disc = ts + (5 if m is None else 60)
                else:
                    next_disc = ts + 60
            if engine.market is not None and ts < engine.market["closes"]:
                book = h.get(KALSHI_HOST, f"{KALSHI_BASE}/markets/{engine.market['ticker']}/orderbook?depth=5")
                quote_received_at = now_ts()
                q = parse_book(book)
                tk = h.get("api.exchange.coinbase.com", "/products/BTC-USD/ticker")
                ref = float(tk["price"])
                ref_ts = datetime.fromisoformat(tk["time"].replace("Z", "+00:00")).timestamp() if tk.get("time") else None
                ts = now_ts()
                with engine.lock:
                    if ts >= engine.market["closes"]:
                        view = engine.step(ts)
                    elif engine.add_row(ts, q, ref, ref_ts, quote_received_at=quote_received_at):
                        view = engine.step(ts)
                        engine.maybe_horizon_notice(ts, telegram_config)
                        engine.last_ok = ts
                    else:
                        view = {"status": "INSUFFICIENT DATA", "note": "out-of-order or invalid receipt time"}
            else:
                view = {"status": "INSUFFICIENT DATA", "note": "no live KXBTC15M market found"}
        except Exception as exc:  # noqa: BLE001 - a failed read is recorded; the page shows SYSTEM INACTIVE
            engine.errors = (engine.errors + [f"{iso(ts)} {type(exc).__name__}: {str(exc)[:120]}"])[-5:]
            view = None
        # minute-scale reporting runs in slow_worker (a separate thread) so quote polling never pauses
        with engine.lock:
            try:
                engine.maybe_live_final5(now_ts())
            except sqlite3.Error:
                engine.errors = (engine.errors + ["final five minute journal unavailable"])[-5:]
            engine.feed_watch(ts)
            intel = market_intel(ts)
            fresh = False
            try:
                mkt = engine.market
                fresh = bool(mkt and engine.rows and engine.usable_quote(ts - mkt["opens"]))
                engine.tox.step(ts, mkt, engine.rows[-1] if engine.rows else None, fresh, intel)
                if engine.cb_history is not None:
                    try:
                        engine.cb_history.refresh(ts)
                    except sqlite3.Error:
                        engine.cb_history.db = None
                    ctx = {"books": engine.cb_history.books, "now": ts, "k_mom120": kalshi_mom120(engine, ts)}
                    engine.chart.step(ts, mkt, engine.rows[-1] if engine.rows else None, fresh, intel, ctx)
                    if ts - engine.chart_summary_at >= 30 or not engine.chart_summary:
                        engine.chart_summary, engine.chart_summary_at = engine.chart.summary(), ts
                    else:
                        engine.chart_summary = dict(engine.chart_summary, **engine.chart.view_cache)
                if ts - engine.tox_summary_at >= 30 or not engine.tox_summary:
                    engine.tox_summary, engine.tox_summary_at = engine.tox.summary(), ts
                else:
                    engine.tox_summary = dict(engine.tox_summary, **engine.tox.view_cache)
            except Exception as exc:  # noqa: BLE001 - the shadow scanner never disturbs the paper service
                engine.errors = (engine.errors + [f"{iso(ts)} opportunity scanner {type(exc).__name__}"])[-5:]
            try:                                   # live BUY/SELL scalps (isolated: never stops the service)
                if engine.targets is not None:
                    mkt_t = engine.market
                    fresh_t = bool(mkt_t and engine.rows and engine.usable_quote(ts - mkt_t["opens"]))
                    engine.targets.step(ts, mkt_t, engine.rows[-1] if engine.rows else None, fresh_t)
                    write_entry_quote(ts, mkt_t, engine.rows[-1] if engine.rows else None, fresh_t)
                    if ts - engine.targets_summary_at >= 30 or not engine.targets_summary:
                        engine.targets_summary, engine.targets_summary_at = engine.targets.summary(), ts
                    else:
                        engine.targets_summary = dict(engine.targets_summary, **engine.targets.last,
                                                      withheld=dict(engine.targets.withheld))
            except Exception as exc:  # noqa: BLE001
                engine.errors = (engine.errors + [f"{iso(ts)} target scalper {type(exc).__name__}"])[-5:]
            try:
                if engine.master is not None and engine.master.due(ts, engine.market):
                    engine.master_last = engine.master.record(ts, engine.market, engine.rows[-1] if engine.rows else None, fresh,
                                         engine.tox.view_cache, engine.chart.view_cache,
                                         kalshi_mom120(engine, ts), intel)
            except Exception as exc:  # noqa: BLE001 - shadow recorder never disturbs the paper service
                engine.errors = (engine.errors + [f"{iso(ts)} master shadow {type(exc).__name__}"])[-5:]
            try:
                if engine.bidshadow is not None:
                    engine.bidshadow.step(ts, engine.market, engine.rows[-1] if engine.rows else None, fresh)
            except Exception as exc:  # noqa: BLE001 - research recorder never disturbs the paper service
                engine.errors = (engine.errors + [f"{iso(ts)} bid shadow {type(exc).__name__}"])[-5:]
            try:
                if engine.bidshadow2 is not None:
                    engine.bidshadow2.step(ts, engine.market, engine.rows[-1] if engine.rows else None, fresh)
                    engine.bidshadow2_errors = 0
            except Exception as exc:  # noqa: BLE001 - registered shadow study never disturbs the paper service
                engine.bidshadow2_errors += 1
                engine.errors = (engine.errors + [f"{iso(ts)} bid shadow 2 {type(exc).__name__}"])[-5:]
                if engine.bidshadow2_errors >= BIDSHADOW2_MAX_ERRORS:
                    engine.bidshadow2 = None
                    engine.bidshadow2_status = f"STOPPED after {BIDSHADOW2_MAX_ERRORS} errors: {type(exc).__name__}: {exc}"[:200]
            try:
                tg = json.loads((HOME / "scalp_telegram_status.json").read_text())
            except (OSError, ValueError):
                tg = {"enabled": False, "note": "sender not running"}
            try:
                recent = engine.outbox.recent(8) if engine.outbox else []
            except sqlite3.Error:
                recent = []
            alive = ts - engine.last_ok <= INACTIVE_S
            try:
                engine.state["account"] = engine.real_positions(now_ts())
            except Exception as exc:  # noqa: BLE001
                engine.errors = (engine.errors + [f"{iso(ts)} account {type(exc).__name__}"])[-5:]
            active_market = engine.market if engine.market and ts < engine.market["closes"] else None
            engine.state.update({
                "generated_at": iso(ts), "build_commit": build_commit, "mode": "PAPER / SHADOW", "live_trading": "DISABLED - manual trading only",
                "telegram": tg, "notices": recent, "active_signal": engine.active_signal,
                "scalp_horizons": engine.horizon_view if view and alive and active_market else None,
                "scalp_horizon_scores": engine.horizon_scores,
                "market_intel": intel,
                "opportunity_scanner": engine.tox_summary,
                "opportunity_scanner_chart2": engine.chart_summary,
                "master_shadow": engine.master.summary() if engine.master is not None else None,
                "bid_shadow": engine.bidshadow.summary() if engine.bidshadow is not None else None,
                "bid_shadow2": bidshadow2_summary(engine),
                "target_scalper": engine.targets_summary,
                "flip_monitor": flip_monitor(engine, ts),
                "sledgehammer": sledgehammer_panel.safe_build(iso(ts), engine.tox_summary, engine.chart_summary,
                                                         engine.master_last, intel, flip_monitor(engine, ts),
                                                         engine.live_final5 if active_market else None,
                                                         bool(active_market)),
                "message_previews": notify.synthetic_previews(ts),
                "live_signals": {
                    "enabled": engine.live_enabled, "experimental": True,
                    "ticker": active_market["ticker"] if active_market else None,
                    "positions": engine.live_scalp.view(ts), "final5": engine.live_final5 if active_market else None,
                },
                "strategy_version": STRATEGY_VERSION,
                "execution_version": EXECUTION_VERSION,
                "target_hit_model_sha256": engine.tp_sha,
                "validation": VALIDATION, "signal_books": SIGNAL_BOOKS,
                "status": (view or {}).get("status", "SYSTEM INACTIVE") if alive else "SYSTEM INACTIVE",
                "market": view,
                "open_positions": [dict(p.to_dict(), unrealized_net_est=engine.unrealized(p, ts) if view else None)
                                   for p in engine.positions.values()],
                "previews": engine.previews[-10:], "errors": engine.errors,
                "strategies": {k: {"label": v["label"], "param": v["param"], "exit": v["exit"]}
                               for k, v in STRATEGIES.items()},
            })
            tmp = HOME / "scalp_latest.json.tmp"
            tmp.write_text(json.dumps(engine.state, default=str))
            os.replace(tmp, HOME / "scalp_latest.json")
        time.sleep(max(0.2, TICK_S - (now_ts() - ts)))


if __name__ == "__main__":
    main()
