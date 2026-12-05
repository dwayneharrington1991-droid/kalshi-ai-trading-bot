"""Smart Scalp PAPER/RESEARCH Telegram notification stream (separate from, and never touching, the opening alerts).

Two halves:
* ``Outbox``: the paper service queues notices into its OWN SQLite file (HOME/notify.sqlite3). Queuing is
  INSERT OR IGNORE on a unique dedup key, so a repeat of the same notice (restart, re-evaluation) is never queued
  twice. The paper service never talks to Telegram.
* ``run_sender``: a separate process (systemd unit kalshi-scalp-telegram) that claims each queued notice
  (QUEUED -> SENDING is recorded BEFORE the send, so a crash can never deliver a notice twice), applies the delivery
  policy (enabled switch, expiry, opening-alert quiet windows, rate limits, per-market caps, age limits), sends it
  through the existing private Telegram credentials file, and records the outcome and delivery latency.

Signals only: this module sends text and nothing else. It never places, cancels or modifies orders and has no
account access. Every message is labelled PAPER / UNVALIDATED. Credentials are read from the same private file
the opening alerts use (mode 0600) and are never logged or written anywhere.
"""
import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import telegram_policy  # noqa: E402  - the authoritative notification policy (owner, 2026-12-02)

HOME = Path(os.environ.get("SCALP_HOME", str(Path.home() / "dual-ai-alerts" / "scalp")))
CRED_FILE = Path(os.path.expanduser(os.environ.get("KALSHI_ALERTS_FILE") or "~/.config/kalshi-8768-alerts.env"))
LABEL = "PAPER / UNVALIDATED · No order is placed."
POSITION_ADVICE = ("PAPER_HOLD", "PAPER_EXIT", "MANUAL_HOLD", "MANUAL_EXIT", "MANUAL_RISK", "RISK_WARNING", "TIME_WARNING",
                   "REAL_EXIT", "REAL_HOLD", "REAL_RISK", "REAL_TIME", "REAL_STALE")

# priorities: higher = more important (survives rate limits first)
P_HOLD, P_BUY, P_INFO, P_EXIT, P_URGENT = 0, 1, 2, 3, 4
LIVE_MODE = "live_experimental"
RESEARCH_FORECAST = "RESEARCH_FORECAST"
RESEARCH_TIMEOUT_S = 2.0
LIVE_ENTRY_REACTION_S = 3.0
LIVE_KINDS = frozenset({"LIVE_BUY", "LIVE_SELL", "LIVE_FINAL5"})
TESTING_BUY, TESTING_SELL = "TESTING_BUY", "TESTING_SELL"   # retired 2026-12-02 (blocked by telegram_policy)
PRED_FINAL5, PRED_BUY, PRED_SELL = "PRED_FINAL5", "PRED_BUY", "PRED_SELL"   # the owner's three-line formats
KIND_PRIORITY = {PRED_FINAL5: P_INFO, PRED_BUY: P_BUY, PRED_SELL: P_EXIT, TESTING_BUY: P_HOLD, TESTING_SELL: P_HOLD, RESEARCH_FORECAST: P_HOLD, "LIVE_BUY": P_BUY, "LIVE_SELL": P_EXIT, "LIVE_FINAL5": P_INFO,"PAPER_BUY": P_BUY, "PAPER_HOLD": P_HOLD, "PAPER_EXIT": P_EXIT, "PAPER_CLOSED": P_INFO,
                 "RISK_WARNING": P_EXIT, "TIME_WARNING": P_INFO, "DATA_STALE": P_URGENT, "DATA_RECOVERED": P_INFO,
                 "FEED_FAILURE": P_URGENT, "FINAL5": P_INFO, "MANUAL_HOLD": P_INFO, "MANUAL_EXIT": P_URGENT,
                 "MANUAL_RISK": P_URGENT, "TEST": P_URGENT,
                 # YOUR real positions (facts from the read-only account sync; assessments experimental)
                 "REAL_FILL": P_URGENT, "REAL_CLOSED": P_URGENT, "ACCOUNT_SYNC": P_URGENT, "REAL_EXIT": P_URGENT,
                 "REAL_RISK": P_URGENT, "REAL_TIME": P_URGENT, "REAL_STALE": P_EXIT, "REAL_HOLD": P_INFO}
# a notice older than this (seconds since it was queued) is not sent: it would describe a past state
MAX_AGE_S = {PRED_FINAL5: 120, PRED_BUY: 10, PRED_SELL: 30, TESTING_BUY: 10, TESTING_SELL: 20, RESEARCH_FORECAST: 5, "PAPER_CLOSED": 900, "FINAL5": 120, "DATA_RECOVERED": 300, "TEST": 600, "REAL_FILL": 600,
             "REAL_CLOSED": 1800, "ACCOUNT_SYNC": 600}
DEFAULT_MAX_AGE_S = 60
ACTIVE_MARKET_KINDS = frozenset({
    PRED_FINAL5, PRED_BUY, PRED_SELL, TESTING_BUY, TESTING_SELL, RESEARCH_FORECAST, "PAPER_BUY", "PAPER_HOLD", "PAPER_EXIT", "MANUAL_HOLD", "MANUAL_EXIT",
    "MANUAL_RISK", "RISK_WARNING", "TIME_WARNING", "FINAL5",
    "REAL_EXIT", "REAL_RISK", "REAL_TIME", "REAL_STALE", "REAL_HOLD",
}) | LIVE_KINDS
# warnings about YOUR confirmed position (risk limit, closing time, stale data, live mismatch)
SAFETY_KINDS = frozenset({"REAL_RISK", "REAL_TIME", "REAL_STALE"})
EXPIRY_MARGIN_S = 1.0         # an expiring signal must arrive with at least this much life left, else not sent

# routine/explanatory notices kept OFF Telegram by default (still recorded and shown on the dashboard)
QUIET_KINDS = frozenset({TESTING_BUY, TESTING_SELL, "PAPER_HOLD", "PAPER_CLOSED", "RISK_WARNING", "TIME_WARNING", "DATA_RECOVERED",
                         "MANUAL_HOLD", "REAL_HOLD", "REAL_EXIT"})

DEFAULT_CONFIG = {
    "delivery_mode": "legacy",
    "enabled": False,               # master switch for the scalp stream (opening alerts are unaffected either way)
    "kinds": sorted(KIND_PRIORITY.keys() - QUIET_KINDS),  # delivered kinds (QUIET_KINDS: dashboard only)
    "per_minute": 6,                # global scalp messages per rolling 60 s (urgent notices get +3 reserve)
    "per_market_low": 12,           # BUY + HOLD messages per 15-minute market
    # seconds after each market open when NOTHING is sent: openings go out ~6-12 s, minute-6 at ~366-371 s
    "quiet_windows": [[0, 30], [360, 390]],
    "hold_min_interval_s": 180,     # HOLD updates per position: state changes only, at most this often
    "buy_min_interval_s": 60,       # BUY notices per (market, side)
}


def now_ts():
    return time.time()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def hms(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%H:%M:%S UTC")


# Owner's local clock (America/Denver; MST/MDT from the tz database, never a fixed offset). UTC is stored internally.
LOCAL_TZ = "America/Denver"


def local_time(t):
    """2:11:40 PM MST / MDT for a UTC epoch."""
    from zoneinfo import ZoneInfo
    d = datetime.fromtimestamp(t, timezone.utc).astimezone(ZoneInfo(LOCAL_TZ))
    return d.strftime("%I:%M:%S %p %Z").lstrip("0")


def ticker_close_ts(ticker):
    """KXBTC15M-26NOV301730-30 closes 17:30 US Eastern on 2026-11-30 -> UTC epoch (None if unparseable/ambiguous)."""
    m = re.search(r"-(\d{2}[A-Z]{3}\d{2})(\d{2})(\d{2})(?:-|$)", ticker or "")
    if not m:
        return None
    try:
        from zoneinfo import ZoneInfo
        d = datetime.strptime(m.group(1) + m.group(2) + m.group(3), "%y%b%d%H%M").replace(
            tzinfo=ZoneInfo("America/New_York"))
    except ValueError:
        return None
    if d.utcoffset() != d.replace(fold=1).utcoffset():
        return None
    return d.timestamp()


def market_elapsed(t, ticker=None, opens=None):
    """'ELAPSED 11:40 / 15:00' since the market opened (different from the local clock time)."""
    if opens is None:
        close = ticker_close_ts(ticker)
        opens = None if close is None else close - 900
    if opens is None:
        return None
    e = int(min(900, max(0, t - opens)))
    return f"ELAPSED {e // 60}:{e % 60:02d} / 15:00"


def cents(p):
    return "—" if p is None else f"{p * 100:.4f}".rstrip("0").rstrip(".") + "¢"


def market_label(ticker):
    """KXBTC15M-26NOV301730-30 -> 'BTC 15M closes 3:30:00 PM MST' (close time in the owner's Mountain Time; unique per
    adjacent market)."""
    close = ticker_close_ts(ticker)
    return f"BTC 15M closes {local_time(close)}" if close is not None else (ticker or "BTC 15M")


def money(x):
    return "—" if x is None else f"{'+' if x >= 0 else '-'}${abs(x):.2f}"


def load_config(path=None):
    cfg = dict(DEFAULT_CONFIG)
    path = Path(path) if path else HOME / "telegram.json"
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    except (OSError, ValueError):
        pass
    return cfg


# ---------------------------------------------------------------------------------------------- outbox (queue)
SCHEMA = """CREATE TABLE IF NOT EXISTS notices(
  id INTEGER PRIMARY KEY, created_at REAL NOT NULL, kind TEXT NOT NULL, priority INTEGER NOT NULL,
  dedup_key TEXT NOT NULL UNIQUE, ticker TEXT, book TEXT, position_id INTEGER, expires_at REAL,
  market_opens REAL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'QUEUED', claimed_at REAL, sent_at REAL,
  message_id TEXT, error TEXT, latency_s REAL);
CREATE INDEX IF NOT EXISTS notices_status ON notices(status, id);
CREATE INDEX IF NOT EXISTS notices_sent ON notices(sent_at);"""


class Outbox:
    def __init__(self, path=None):
        self.path = Path(path) if path else HOME / "notify.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=1.0, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=1000")
        self.db.executescript(SCHEMA)

    def queue(self, ts, kind, dedup_key, text, *, ticker=None, book=None, position_id=None, expires_at=None,
              market_opens=None):
        """True if newly queued; False if this dedup key was queued before (never queued twice)."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO notices(created_at,kind,priority,dedup_key,ticker,book,position_id,expires_at,"
            "market_opens,text) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (ts, kind, KIND_PRIORITY.get(kind, P_INFO), dedup_key, ticker, book, position_id, expires_at,
             market_opens, text))
        return cur.rowcount == 1

    def invalidate_position(self, ticker, position_id):
        """Suppress pending advice for this closed position, keeping delivery history."""
        placeholders = ",".join("?" for _ in POSITION_ADVICE)
        self.db.execute(
            "UPDATE notices SET status='POSITION_CHANGED_NOT_SENT', error='position closed before delivery' "
            "WHERE status='QUEUED' AND ticker=? AND position_id=? "
            f"AND kind IN ({placeholders})",
            (ticker, position_id, *POSITION_ADVICE),
        )

    def buy_delivered_at(self, key):
        row = self.db.execute(
            "SELECT sent_at FROM notices WHERE dedup_key=? AND kind='LIVE_BUY' AND status='SENT' "
            "AND sent_at >= created_at AND sent_at < expires_at", (key,)
        ).fetchone()
        return row[0] if row else None

    def recent(self, n=10):
        cols = ("id", "created_at", "kind", "ticker", "book", "expires_at", "status", "sent_at", "latency_s", "error")
        return [dict(zip(cols, r)) for r in self.db.execute(
            f"SELECT {','.join(cols)} FROM notices ORDER BY id DESC LIMIT ?", (n,))]

    def summary(self, since):
        counts = dict(self.db.execute("SELECT status, COUNT(*) FROM notices WHERE created_at>=? GROUP BY status",
                                      (since,)).fetchall())
        lat = sorted(x for (x,) in self.db.execute(
            "SELECT latency_s FROM notices WHERE status='SENT' AND created_at>=? AND latency_s IS NOT NULL", (since,)))
        return {"by_status": counts, "sent": counts.get("SENT", 0),
                "latency_median_s": lat[len(lat) // 2] if lat else None, "latency_max_s": lat[-1] if lat else None}


# ---------------------------------------------------------------------------------------------- message formats
def _head(title):
    return [f"🧪 {title}", LABEL]


def _sz(x):
    return "—" if x is None else f"{x:g}"


def live_buy(ticker, side, ask, expiry, created):
    seconds = max(0, int(expiry - created))
    return (f"🟢 BUY {side} — {cents(ask)}\nBTC 15M · {ticker} · EXP · Expires in {seconds}s at {hms(expiry)}")


def live_sell(ticker, side, bid):
    return f"🔴 SELL {side} — {cents(bid)}\nBTC 15M · {ticker} · EXP · Hypothetical exit"


def live_final5(ticker, forecast):
    return f"🎯 FINAL 5 MIN — {forecast}\nBTC 15M · {ticker} · EXP · Settlement forecast"


def paper_buy(ticker, side, ask, ask_size, bid, bid_size, signal_ts, expires_ts, books, validation_label):
    """🟢 PAPER BUY DOWN — 22¢ / BTC 15M 17:30 ET · Expires in 5s. Strategy detail stays on the dashboard."""
    secs = max(0, round(expires_ts - signal_ts))
    el = market_elapsed(signal_ts, ticker)
    return (f"🟢 PAPER BUY {side} — {cents(ask)}\n"
            f"TIME {local_time(signal_ts)} · Expires in {secs}s ({local_time(expires_ts)})"
            f"{' · ' + el if el else ''} · {market_label(ticker)}")


def paper_position(title, pos, bid, bid_size, net_est, reason, seconds_left):
    """Paper (or user-typed fallback) position advice in two lines; full-size executable bid required."""
    qty = pos["qty"]
    executable = bid is not None and 0 < bid < 1 and bid_size is not None and bid_size >= qty
    price = cents(bid) if executable else "no bid for full size"
    who = "your typed position" if pos.get("book") == "manual" else f"paper #{pos['id']}"
    if "EXIT" in title:
        head = f"🔴 {'EXIT WATCH' if pos.get('book') == 'manual' else 'PAPER EXIT'} {pos['side']} — {price}"
    elif "RISK" in title:
        head = f"⚠️ NEAR RISK LIMIT {pos['side']} — {price}"
    elif "TIME" in title:
        head = f"⏱ {max(0, seconds_left)}s LEFT {pos['side']} — {price}"
    else:
        head = f"🟡 HOLD {pos['side']} — {price}"
    est = f"Est. net {money(net_est)}" if executable and net_est is not None else "Value unknown"
    return f"{head}\n{est} · {market_label(pos['ticker'])} · {who} · Manual decision"


def paper_closed(pos, exit_px, net, reason, hold_s):
    outcome = "WIN" if net > 0 else "LOSS" if net < 0 else "FLAT"
    return (f"PAPER CLOSED {pos['side']} — {cents(exit_px)} · NET {money(net)} ({outcome})\n"
            f"{market_label(pos['ticker'])} · paper #{pos['id']}")


def real_position(v):
    """YOUR account-confirmed position (quantity/entry are facts; the state is an assessment). Two lines."""
    side, state, bid = v["side"], v["state"], v.get("bid")
    hard = v.get("level") == "risk"
    mk = market_label(v["ticker"])
    est = f"Est. net {money(v.get('net_est'))}" if v.get("net_est") is not None else "Value unknown"
    held = f"you hold {v['qty']:g} @ {cents(v['avg_entry'])}"
    if state == "EXIT WATCH" and hard:
        head = (f"⚠️ RISK LIMIT {side} — {cents(bid)}" if "risk" in v["reason"]
                else f"⚠️ CLOSING SOON {side} — {cents(bid)}")
        tail = "Manual decision"
    elif state == "EXIT WATCH":
        head = f"🔴 EXIT WATCH {side} — {cents(bid)}"
        tail = ("Estimated net profit available · Manual decision" if "target" in v["reason"]
                else "Experimental · Manual decision")
    elif state == "RISK LIMIT APPROACHING":
        head, tail = f"⚠️ NEAR RISK LIMIT {side} — {cents(bid)}", "Manual decision"
    elif state == "TIME RUNNING OUT":
        head, tail = f"⏱ {v.get('seconds_left')}s LEFT {side} — {cents(bid)}", "Manual decision"
    elif state == "NO BID":
        head = f"⚠️ NO FULL-SIZE BID {side}"
        tail = f"bid size below your {v['qty']:g} contracts · value unknown"
    elif state == "DATA STALE":
        head, tail = f"⚠️ DATA STALE {side} — value unknown", v["reason"]
    elif state == "CHECK POSITION":
        head, tail = f"⚠️ CHECK POSITION {side}", "account and fills disagree"
    else:
        head, tail = f"🟡 HOLD {side} — {cents(bid)}", "Experimental"
    when = ""
    if v.get("quote_at"):
        try:
            when = f"TIME {local_time(datetime.fromisoformat(v['quote_at']).timestamp())} · "
        except (TypeError, ValueError):
            when = ""
    return f"{head}\n{when}{est} · {held} · {mk} · {tail}"


# --- Sledgehammer 1 message formats. Built and tested, but NOT in KIND_PRIORITY, so the outbox cannot deliver
# them; they become routable only after prospective validation and owner approval.
def hm(t):
    """'2:00 PM' (owner's format) for a UTC epoch."""
    from zoneinfo import ZoneInfo
    return telegram_policy.hm(datetime.fromtimestamp(t, timezone.utc).astimezone(ZoneInfo(LOCAL_TZ)))


def pred_buy(side, at_ts, ask, target):
    """BUY SIGNAL — only with a model-produced executable SELL target (no target -> no BUY)."""
    if target is None or ask is None or ask > telegram_policy.SCALP_MAX_BUY + 1e-9:   # owner's 70% hard maximum
        return None
    pc = telegram_policy.pct
    mark = "🟢 BUY UP" if side == "UP" else "🔴 BUY DOWN"
    return f"BUY SIGNAL — {hm(at_ts)}\n{mark} @ {pc(ask)}\nSELL {side} @ {pc(target)} — NEXT 2–5 MIN"


def pred_sell(side, at_ts, bid, reason):
    """SELL SIGNAL. reason: TARGET REACHED | FORECAST DETERIORATED | WINDOW ENDED."""
    px = telegram_policy.pct(bid) if bid is not None else "unavailable"
    return f"SELL SIGNAL — {hm(at_ts)}\nSELL {side} @ {px}\n{reason}"


# retired formats kept only for old callers/tests; telegram_policy refuses their kinds
def testing_buy(side, at_ts, ask, target=None, status="TESTING"):
    return pred_buy(side, at_ts, ask, target) or f"BUY SIGNAL — {hm(at_ts)}\nBUY {side} @ {cents(ask)}\nSELL TARGET unavailable"


def testing_sell(side, at_ts, bid, reason, status="TESTING"):
    return pred_sell(side, at_ts, bid, reason)


def _pct(p):
    return "—" if p is None else f"{round(p * 100)}¢"


def buy_signal(side, at_ts, entry, target, exit_lo, exit_hi, window_lo_s, window_hi_s, target_hit_p):
    return (f"🟢 BUY SIGNAL — {side}\nTime: {local_time(at_ts)}\nEntry: {_pct(entry)}\nPredicted target: {_pct(target)}\n"
            f"Exit zone: {_pct(exit_lo)}–{_pct(exit_hi)}\nSell window: {window_lo_s // 60}–{window_hi_s // 60} min\n"
            f"Target-hit confidence: {round(target_hit_p * 100)}% (calibrated)")


def sell_signal(side, at_ts, entry, exit_px, reason):
    return (f"🔴 SELL SIGNAL — {side}\nTime: {local_time(at_ts)}\nEntry: {_pct(entry)}\nExit: {_pct(exit_px)}\n"
            f"Reason: {reason}")


def flip_warning(from_side, to_side, entry, target, seconds_left, flip_p):
    return (f"🚨 FLIP WARNING!\nPotential flip: {from_side} → {to_side}\nEntry: {_pct(entry)}\nPredicted target: {_pct(target)}\n"
            f"Time remaining: {int(seconds_left)} s\nFlip confidence: {round(flip_p * 100)}% (calibrated settlement-flip)")


def flip_cancelled(reason="reversal forecast no longer supported"):
    return f"⚠️ FLIP WARNING CANCELLED\nReason: {reason}"


def synthetic_previews(at_ts):
    """Dashboard-only previews of the owner's formats with made-up numbers, clearly labelled. Never queued or sent."""
    tag = "SYNTHETIC PREVIEW — NOT A SIGNAL"
    return [f"[{tag}]\n" + m for m in (
        pred_buy("UP", at_ts, 0.30, 0.65),
        pred_sell("UP", at_ts, 0.65, "TARGET REACHED"),
        final5_call("KXBTC15M-26DEC011915-15", "DOWN", 0.81, at_ts, {"n": 50, "correct": 46}))]


def real_closing(v, left, at_ts):
    """⏱️ MARKET CLOSING SOON for a confirmed position; price and net only from a fresh full-size bid."""
    priced = v.get("bid") is not None and v.get("net_est") is not None and v.get("state") not in ("NO BID", "DATA STALE")
    value = (f"CURRENT BID: {cents(v['bid'])} · ESTIMATED NET P&L: {money(v['net_est'])}" if priced
             else "CURRENT EXECUTABLE VALUE UNKNOWN")
    return (f"⏱️ MARKET CLOSING SOON\n{v['side']} CONTRACT · {v['qty']:g} @ {cents(v['avg_entry'])} · "
            f"TIME REMAINING: {int(left)} SECONDS\n{value}\nTIME {local_time(at_ts)} · MANUAL DECISION REQUIRED")


def final5_call(ticker, forecast, p_call, at_ts, history=None, unavailable=False, status=None):
    """FINAL 5 MIN, exactly three lines (owner's format). Confidence = this system's own MEASURED hit rate for past
    calls at the same price level (prospective records, n >= FINAL5_HISTORY_MIN), else 'not calibrated'. The Kalshi
    price is never shown as a confidence. WAIT carries none."""
    head = f"FINAL 5 MIN — {hm(at_ts)}"
    if unavailable or forecast not in ("UP", "DOWN") or p_call is None:
        return f"{head}\n{telegram_policy.DIRECTION['WAIT']}\nConfidence: none"
    if history and history.get("n", 0) >= FINAL5_HISTORY_MIN:
        conf = f"Confidence: {round(100 * history['correct'] / history['n'])}%"
    else:
        conf = "Confidence: not calibrated"
    return f"{head}\n{telegram_policy.DIRECTION[forecast]}\n{conf}"


FINAL5_HISTORY_MIN = 30


def final5_short(ticker, forecast):
    """🎯 FINAL 5 MIN — UP / Forecast: closes UP · Research only (the detailed outlook stays on the dashboard)."""
    line2 = "No clear call" if forecast == "WAIT" else f"Forecast: closes {forecast}"
    return f"🎯 FINAL 5 MIN — {forecast}\n{line2} · {market_label(ticker)} · Research only"


def manual_notice(text):
    return f"SMART SCALP · User-reported position · informational\n{text}\nNOT VALIDATED · No order is placed."


def feed_notice(title, detail):
    return "\n".join([f"🧪 SCALP {title}", detail + (" Signals paused." if "RECOVERED" not in title else "")])


def final5_notice(text):
    return "\n".join(["🔭 SMART SCALP · FINAL 5-MINUTE OUTLOOK (research)",
                      "Separate from the MINUTE-6 FINAL opening alert. UNVALIDATED; not a buy recommendation.", text])


# ---------------------------------------------------------------------------------------------- delivery policy
def research_forecast(view):
    sides = view["contracts"]
    lines = []
    directional = False
    for horizon in (120, 180, 240, 300):
        tags = [
            f"{side} {forecast['bid_direction']}"
            for side, book in sides.items()
            if (forecast := book["forecasts"][horizon])["bid_direction"] in ("RISE", "FALL")
        ]
        directional |= bool(tags)
        lines.append(f"{horizon // 60} MIN: " + (" / ".join(tags) if tags else "WAIT"))
    if not directional:
        return None
    return "\n".join([
        "📊 BTC SMART SCALP — FORECAST", *lines,
        f"TIME {local_time(view['prediction_quote_received_at'])} · "
        f"{market_elapsed(view['prediction_quote_received_at'], opens=view['closes_at'] - 900)} · "
        f"{market_label(view['ticker'])}",
        "RESEARCH / UNVALIDATED · No automatic order",
    ])


def quiet(now, market_opens, windows):
    """Seconds until the current quiet window ends (0 if not in one). Windows are relative to the market open; a
    notice without a market uses the 15-minute grid (all KXBTC15M markets open on it)."""
    base = market_opens if market_opens is not None else now - (now % 900)
    t = (now - base) % 900
    for lo, hi in windows:
        if lo <= t < hi:
            return hi - t
    return 0.0


def decide(n, now, cfg, sent_recent, sent_low_by_market):
    """('SEND', None) | ('DEFER', None) | (final status, reason). n: dict row. Pure function (tested)."""
    if not cfg.get("enabled"):
        return "DISABLED_NOT_SENT", "scalp stream disabled"
    live = cfg.get("delivery_mode") == LIVE_MODE
    if cfg.get("delivery_mode", "legacy") not in ("legacy", LIVE_MODE):
        return "DISABLED_NOT_SENT", "unknown delivery mode"
    if live and (not n["ticker"] or n["market_opens"] is None or not n["market_opens"] <= n["created_at"] <= now):
        return "STALE_NOT_SENT", "live notice has no valid market clock"
    if live != (n["kind"] in LIVE_KINDS):
        return "KIND_DISABLED_NOT_SENT", "different scalp delivery mode"
    if not live and n["kind"] not in cfg.get("kinds", ()):
        return "KIND_DISABLED_NOT_SENT", f"{n['kind']} disabled"
    if n["kind"] in (TESTING_BUY, TESTING_SELL) and (
        not n["ticker"] or n["market_opens"] is None
        or not n["market_opens"] <= n["created_at"] <= now < n["market_opens"] + 900
    ):
        return "STALE_NOT_SENT", "TESTING signal has no valid active-market clock"
    if (
        n["kind"] in ACTIVE_MARKET_KINDS
        and n["market_opens"] is not None
        and now >= n["market_opens"] + 900
    ):
        return "EXPIRED_NOT_SENT", "market closed before delivery"
    if n["kind"] == RESEARCH_FORECAST and (
        not n["ticker"] or n["market_opens"] is None or not n["market_opens"] <= n["created_at"] <= now
    ):
        return "STALE_NOT_SENT", "research notice has no valid market clock"
    if (n["kind"] in ("PAPER_BUY", RESEARCH_FORECAST) or live) and n["expires_at"] is None:
        return "EXPIRED_NOT_SENT", "notice has no verified expiry"
    margin = {RESEARCH_FORECAST: RESEARCH_TIMEOUT_S, "LIVE_BUY": LIVE_ENTRY_REACTION_S}.get(
        n["kind"], EXPIRY_MARGIN_S)
    if n["expires_at"] is not None and now >= n["expires_at"] - margin:
        return "EXPIRED_NOT_SENT", f"signal expired {now - n['expires_at']:+.1f} s before delivery"
    if now - n["created_at"] > MAX_AGE_S.get(n["kind"], DEFAULT_MAX_AGE_S):
        return "STALE_NOT_SENT", f"queued {now - n['created_at']:.0f} s ago"
    windows = cfg.get("quiet_windows", [])
    if n["kind"] in SAFETY_KINDS:
        # Real-position safety alerts are not held for the opening/minute-6 windows: a 10 s quote-bound warning held
        # 30 s would be dropped for good. They come from a separate sender, so they never delay the opening alerts.
        windows = []
    if n["kind"] == RESEARCH_FORECAST:
        windows = [*windows, *DEFAULT_CONFIG["quiet_windows"]]
    wait = quiet(now, n["market_opens"], windows)
    if n["kind"] == RESEARCH_FORECAST and quiet(now + RESEARCH_TIMEOUT_S, n["market_opens"], windows):
        return "SUPPRESSED_OPENING_WINDOW", "delivery budget overlaps an opening-alert quiet window"
    if wait > 0:
        if n["expires_at"] is not None and now + wait >= n["expires_at"] - margin:
            return "SUPPRESSED_OPENING_WINDOW", "would expire inside an opening-alert quiet window"
        return "DEFER", None
    if n["priority"] <= P_BUY and n["ticker"] and sent_low_by_market.get(n["ticker"], 0) >= cfg["per_market_low"]:
        return "RATE_LIMITED_NOT_SENT", "per-market BUY/HOLD cap reached"
    limit = cfg["per_minute"] + (3 if n["priority"] >= P_EXIT else 0)
    if sent_recent >= limit:
        if n["priority"] <= P_HOLD:
            return "RATE_LIMITED_NOT_SENT", "rate limit (HOLD dropped first)"
        return "DEFER", None
    return "SEND", None


class TelegramHTTPRejected(Exception):
    """HTTP status only. The request URL and provider body may contain credentials."""

    def __init__(self, status):
        self.status = status


def telegram_send(cfg_cred, text, *, timeout=8):
    req = Request(f"https://api.telegram.org/bot{cfg_cred['TELEGRAM_BOT_TOKEN']}/sendMessage",
                  data=urlencode({"chat_id": cfg_cred["TELEGRAM_CHAT_ID"], "text": text,
                                  "disable_web_page_preview": "true"}).encode(), method="POST")
    try:
        with urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read() or b"{}")
    except HTTPError as exc:
        exc.close()
        raise TelegramHTTPRejected(exc.code) from None
    except OSError:
        raise RuntimeError("Telegram transport failed") from None
    if not isinstance(body, dict) or body.get("ok") is not True:
        raise RuntimeError("Telegram response unverified")
    result = body.get("result")
    if not isinstance(result, dict) or type(result.get("message_id")) is not int:
        raise RuntimeError("Telegram delivery acknowledgement unverified")
    return str(result["message_id"])


def load_credentials(path=CRED_FILE):
    cfg = {}
    try:
        if path.is_file() and (path.stat().st_mode & 0o077) == 0:          # private files only (as the openings)
            for line in path.read_text().splitlines():
                k, sep, v = line.strip().partition("=")
                if sep and k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                    cfg[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return cfg if cfg.get("TELEGRAM_BOT_TOKEN") and cfg.get("TELEGRAM_CHAT_ID") else None


ENTRY_QUOTE_FILE = HOME / "scalp_entry_quote.json"   # written every engine second by smart_scalp_service
ENTRY_QUOTE_MAX_AGE_S = 3.0


def buy_side(text):
    lines = (text or "").splitlines()
    line = lines[1] if len(lines) > 1 else ""
    return "UP" if line.startswith("🟢 BUY UP") else "DOWN" if line.startswith("🔴 BUY DOWN") else None


ENTRY_EXCHANGE_MAX_AGE_S = 10.0     # = research_scalp.MAX_QUOTE_AGE_S: the exchange quote itself, not the file write
ENTRY_MOVE_TOLERANCE = 0.01        # advertised whole-percent price vs current ask (display rounding)
ENTRY_MIN_TARGET_NET = 0.01


def _taker_fee(price):
    """Kalshi quadratic taker fee per contract rounded up to the cent (research_scalp.fee, multiplier 1)."""
    return math.ceil(round(7 * price * (1 - price), 9)) / 100


def _advertised(text):
    """(buy, sell target) probabilities parsed from a BUY SIGNAL's lines 2 and 3, or (None, None)."""
    lines = (text or "").splitlines()
    try:
        buy = float(lines[1].split(" @ ")[1].rstrip("%")) / 100
        sell = float(lines[2].split(" @ ")[1].split("%")[0]) / 100
        return buy, sell
    except (IndexError, ValueError):
        return None, None


def entry_quote_check(ticker, side, now, path=None, text=None):
    """(True, None) only if the engine's latest FRESH executable ask for this contract side is <= the 70% hard
    maximum with size >= 1, for the same market, and the EXCHANGE quote (not just the file write) is recent. With the
    BUY text: the ask has not risen above the advertised entry and the advertised SELL target still clears fees.
    Anything unknown -> (False, reason): the BUY is withheld."""
    try:
        q = json.loads(Path(path or ENTRY_QUOTE_FILE).read_text())
    except (OSError, ValueError):
        return False, "no current executable quote at delivery"
    if not isinstance(q, dict) or q.get("ticker") != ticker or side not in ("UP", "DOWN"):
        return False, "executable quote is for a different market"
    written = q.get("written_at")
    if not isinstance(written, (int, float)) or not -1.0 <= now - written <= ENTRY_QUOTE_MAX_AGE_S or not q.get("fresh"):
        return False, "executable quote not fresh at delivery"
    received = q.get("quote_received_at")
    if not isinstance(received, (int, float)) or not -1.0 <= now - received <= ENTRY_EXCHANGE_MAX_AGE_S:
        return False, "exchange quote stale at delivery"
    s = q.get(side) or {}
    ask, size = s.get("ask"), s.get("size")
    if not isinstance(ask, (int, float)) or not 0 < ask < 1 or not isinstance(size, (int, float)) or size < 1:
        return False, "no executable ask with size at delivery"
    if ask > telegram_policy.SCALP_MAX_BUY + 1e-9:
        return False, f"executable ask {ask:.2f} above the {telegram_policy.SCALP_MAX_BUY:.0%} hard maximum at delivery"
    if ask < telegram_policy.SCALP_MIN_BUY - 1e-9 and not telegram_policy.SCALP_VALIDATED_BELOW_MIN:
        return False, "executable ask below 20c without validated evidence at delivery"
    if ask > telegram_policy.SCALP_PREFERRED_MAX_BUY + 1e-9 and not telegram_policy.SCALP_VALIDATED_HIGH_BAND:
        return False, "executable ask in 66-70c without validated after-fee expectancy at delivery"
    if text is not None:
        buy, sell = _advertised(text)
        if buy is None:
            return False, "advertised entry unreadable at delivery"
        if ask > buy + ENTRY_MOVE_TOLERANCE + 1e-9:
            return False, f"executable ask {ask:.2f} above the advertised entry {buy:.2f} at delivery"
        min_target_net = (telegram_policy.SCALP_HIGH_PRICE_MIN_NET
                          if ask > telegram_policy.SCALP_PREFERRED_MAX_BUY + 1e-9 else ENTRY_MIN_TARGET_NET)
        if not 0 < sell < 1 or sell - ask - _taker_fee(sell) - _taker_fee(ask) < min_target_net - 1e-9:
            return False, "advertised SELL target no longer clears required net upside after fees at delivery"
    return True, None


def sender_pass(ob, cfg, cred, now, send=telegram_send, *, clock=None, entry_check=None):
    """One delivery pass over QUEUED notices (highest priority first). Returns list of (id, status).
    entry_check(ticker, side, now) -> (ok, reason): re-validates a PRED_BUY's fresh executable ask immediately before
    delivery (owner's 70% hard maximum); run_sender always passes entry_quote_check."""
    done = []
    rows = ob.db.execute("SELECT id, created_at, kind, priority, ticker, expires_at, market_opens, text FROM notices "
                         "WHERE status='QUEUED' ORDER BY priority DESC, id LIMIT 50").fetchall()
    for id_, created, kind, prio, ticker, exp, opens, text in rows:
        if clock is not None:
            now = clock()
        n = {"id": id_, "created_at": created, "kind": kind, "priority": prio, "ticker": ticker, "expires_at": exp,
             "market_opens": opens}
        sent_recent = ob.db.execute("SELECT COUNT(*) FROM notices WHERE sent_at>=?", (now - 60,)).fetchone()[0]
        low = dict(ob.db.execute("SELECT ticker, COUNT(*) FROM notices WHERE status='SENT' AND priority<=? AND "
                                 "created_at>=? GROUP BY ticker", (P_BUY, now - 1800)).fetchall())
        verdict, reason = decide(n, now, cfg, sent_recent, low)
        if verdict in ("SEND", "DEFER", "RATE_LIMITED_NOT_SENT"):
            # Copilot 1ad9483: a policy-violating notice is blocked at once, never parked behind a quiet-window DEFER
            allowed, why = telegram_policy.check(kind, text)
            if not allowed:
                ob.db.execute("UPDATE notices SET status='POLICY_BLOCKED', error=? WHERE id=? AND status='QUEUED'",
                              (why, id_))
                done.append((id_, "POLICY_BLOCKED"))
                continue
        if verdict == "DEFER":
            continue
        if verdict != "SEND":
            ob.db.execute("UPDATE notices SET status=?, error=? WHERE id=? AND status='QUEUED'", (verdict, reason, id_))
            done.append((id_, verdict))
            continue
        if cred is None:
            ob.db.execute("UPDATE notices SET status='NO_CREDENTIALS', error='private credentials file unusable' "
                          "WHERE id=? AND status='QUEUED'", (id_,))
            done.append((id_, "NO_CREDENTIALS"))
            continue
        # claim BEFORE sending: a crash after this point can never cause a second delivery
        if ob.db.execute("UPDATE notices SET status='SENDING', claimed_at=? WHERE id=? AND status='QUEUED'",
                         (now, id_)).rowcount != 1:
            continue
        if clock is not None:
            status, reason = decide(n, clock(), cfg, sent_recent, low)
            if status != "SEND":
                status = "QUIET_WINDOW_NOT_SENT" if status == "DEFER" else status
                ob.db.execute("UPDATE notices SET status=?, error=? WHERE id=? AND status='SENDING'",
                              (status, reason or "opening-alert quiet window began after claim", id_))
                done.append((id_, status))
                continue
        if kind == PRED_BUY and entry_check is not None:
            try:
                ok_px, why_px = entry_check(ticker, buy_side(text), clock() if clock is not None else now, text=text)
            except Exception:  # noqa: BLE001 - unknown price at delivery -> withhold the BUY
                ok_px, why_px = False, "entry price check failed"
            if not ok_px:
                ob.db.execute("UPDATE notices SET status='ENTRY_PRICE_NOT_SENT', error=? WHERE id=? AND status='SENDING'",
                              (why_px, id_))
                done.append((id_, "ENTRY_PRICE_NOT_SENT"))
                continue
        try:
            if kind == RESEARCH_FORECAST and send is telegram_send:
                mid = send(cred, text, timeout=RESEARCH_TIMEOUT_S)
            else:
                mid = send(cred, text)
            t_sent = clock() if clock is not None else now_ts()
            late = exp is not None and t_sent > exp
            ob.db.execute("UPDATE notices SET status=?, sent_at=?, message_id=?, latency_s=? WHERE id=?",
                          ("SENT", t_sent, mid, round(t_sent - created, 3), id_))
            if late:
                ob.db.execute("UPDATE notices SET error='delivered after expiry' WHERE id=?", (id_,))
            done.append((id_, "SENT"))
        except Exception as exc:  # noqa: BLE001 - recorded; never retried (at-most-once)
            error = (
                f"Telegram HTTP {exc.status}"
                if isinstance(exc, TelegramHTTPRejected) and type(exc.status) is int
                else "Telegram send failed or acknowledgement unverified"
            )
            ob.db.execute("UPDATE notices SET status='FAILED', error=? WHERE id=?", (error, id_))
            done.append((id_, "FAILED"))
        now = now_ts()
    return done


def watchdog(ob, now, latest_path, state):
    """Feed/service failure notices from OUTSIDE the paper service (works even when it has died)."""
    try:
        age = now - latest_path.stat().st_mtime
    except OSError:
        age = float("inf")
    if age > 60 and not state.get("down_since"):
        state["down_since"] = now
        ob.queue(now, "FEED_FAILURE", f"FEED_FAILURE|{int(now)}", feed_notice(
            "SCALP SERVICE / FEED DOWN", f"The paper scalp service has not updated for {min(age, 9999):.0f} s."))
    elif age <= 10 and state.get("down_since"):
        ob.queue(now, "DATA_RECOVERED", f"SERVICE_RECOVERED|{int(state['down_since'])}", feed_notice(
            "SCALP SERVICE RECOVERED", f"Updating again after {now - state['down_since']:.0f} s."))
        state["down_since"] = None


def write_status(ob, cfg, cred, now, last_error):
    s = {"updated_at": iso(now), "enabled": bool(cfg.get("enabled")), "credentials": cred is not None,
         "last_hour": ob.summary(now - 3600), "last_24h": ob.summary(now - 86400), "last_error": last_error,
         "quiet_windows": cfg.get("quiet_windows"), "per_minute": cfg.get("per_minute"),
         "mode": "PAPER / RESEARCH notifications only; no orders"}
    last = ob.db.execute("SELECT MAX(sent_at) FROM notices WHERE status='SENT'").fetchone()[0]
    s["last_sent_at"] = iso(last) if last else None
    tmp = HOME / "scalp_telegram_status.json.tmp"
    tmp.write_text(json.dumps(s))
    os.replace(tmp, HOME / "scalp_telegram_status.json")


def run_sender(poll_s=0.5):
    ob = Outbox()
    state, last_error, next_status = {}, None, 0.0
    cred = load_credentials()
    while True:
        now = now_ts()
        cfg = load_config()
        try:
            watchdog(ob, now, HOME / "scalp_latest.json", state)
            for id_, st in sender_pass(ob, cfg, cred, now, clock=now_ts, entry_check=entry_quote_check):
                if st == "FAILED":
                    last_error = ob.db.execute("SELECT error FROM notices WHERE id=?", (id_,)).fetchone()[0]
        except sqlite3.Error as exc:
            last_error = f"sqlite: {exc}"
        if now >= next_status:
            next_status = now + 5
            try:
                write_status(ob, cfg, cred, now, last_error)
            except (OSError, sqlite3.Error):
                pass
        time.sleep(poll_s)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="run the delivery loop")
    ap.add_argument("--check", action="store_true", help="credentials usable? (prints yes/no only)")
    ap.add_argument("--queue-test", metavar="KIND", help="queue a clearly marked TEST notice of this sample kind")
    a = ap.parse_args(argv)
    if a.check:
        print("telegram credentials usable:", "yes" if load_credentials() else "no")
        return 0
    if a.queue_test:
        now = now_ts()
        ob = Outbox()
        ok = ob.queue(now, "TEST", f"TEST|{a.queue_test}|{int(now)}",
                      "🧪 SMART SCALP · DELIVERY TEST (not a signal)\n" + LABEL + f"\nSample kind: {a.queue_test}\n"
                      f"Queued {hms(now)}. Opening alerts are unaffected.", expires_at=None)
        print("queued" if ok else "duplicate")
        return 0
    if a.run:
        run_sender()
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
