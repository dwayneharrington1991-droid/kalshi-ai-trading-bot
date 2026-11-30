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
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HOME = Path(os.environ.get("SCALP_HOME", str(Path.home() / "dual-ai-alerts" / "scalp")))
CRED_FILE = Path(os.path.expanduser(os.environ.get("KALSHI_ALERTS_FILE") or "~/.config/kalshi-8768-alerts.env"))
LABEL = "PAPER / UNVALIDATED · No order is placed."
POSITION_ADVICE = ("PAPER_HOLD", "PAPER_EXIT", "MANUAL_HOLD", "MANUAL_EXIT", "MANUAL_RISK", "RISK_WARNING", "TIME_WARNING",
                   "REAL_EXIT", "REAL_HOLD", "REAL_RISK", "REAL_TIME", "REAL_STALE")

# priorities: higher = more important (survives rate limits first)
P_HOLD, P_BUY, P_INFO, P_EXIT, P_URGENT = 0, 1, 2, 3, 4
KIND_PRIORITY = {"PAPER_BUY": P_BUY, "PAPER_HOLD": P_HOLD, "PAPER_EXIT": P_EXIT, "PAPER_CLOSED": P_INFO,
                 "RISK_WARNING": P_EXIT, "TIME_WARNING": P_INFO, "DATA_STALE": P_URGENT, "DATA_RECOVERED": P_INFO,
                 "FEED_FAILURE": P_URGENT, "FINAL5": P_INFO, "MANUAL_HOLD": P_INFO, "MANUAL_EXIT": P_URGENT,
                 "MANUAL_RISK": P_URGENT, "TEST": P_URGENT,
                 # YOUR real positions (facts from the read-only account sync; assessments experimental)
                 "REAL_FILL": P_URGENT, "REAL_CLOSED": P_URGENT, "ACCOUNT_SYNC": P_URGENT, "REAL_EXIT": P_URGENT,
                 "REAL_RISK": P_URGENT, "REAL_TIME": P_URGENT, "REAL_STALE": P_EXIT, "REAL_HOLD": P_INFO}
# a notice older than this (seconds since it was queued) is not sent: it would describe a past state
MAX_AGE_S = {"PAPER_CLOSED": 900, "FINAL5": 120, "DATA_RECOVERED": 300, "TEST": 600, "REAL_FILL": 600,
             "REAL_CLOSED": 1800, "ACCOUNT_SYNC": 600}
DEFAULT_MAX_AGE_S = 60
ACTIVE_MARKET_KINDS = frozenset({
    "PAPER_BUY", "PAPER_HOLD", "PAPER_EXIT", "MANUAL_HOLD", "MANUAL_EXIT",
    "MANUAL_RISK", "RISK_WARNING", "TIME_WARNING", "FINAL5",
    "REAL_EXIT", "REAL_RISK", "REAL_TIME", "REAL_STALE", "REAL_HOLD",
})
EXPIRY_MARGIN_S = 1.0         # an expiring signal must arrive with at least this much life left, else not sent

DEFAULT_CONFIG = {
    "enabled": False,               # master switch for the scalp stream (opening alerts are unaffected either way)
    "kinds": sorted(KIND_PRIORITY),  # which notice kinds may be delivered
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


def cents(p):
    return "—" if p is None else f"{p * 100:.4f}".rstrip("0").rstrip(".") + "¢"


def money(x):
    return "—" if x is None else f"{'+' if x >= 0 else '-'}${abs(x):.2f}"


def load_config(path=None):
    cfg = dict(DEFAULT_CONFIG)
    path = Path(path) if path else HOME / "telegram.json"
    try:
        cfg.update({k: v for k, v in json.loads(path.read_text()).items() if k in DEFAULT_CONFIG})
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


def paper_buy(ticker, side, ask, ask_size, bid, bid_size, signal_ts, expires_ts, books, validation_label):
    plans = []
    for name, (kind, target, stop, _) in books:
        if kind == "trail":
            plan = f"trail starts at +{cents(target)} net"
        elif target is not None:
            plan = f"target +{cents(target)} net after fees"
        else:
            plan = "held to settlement"
        risk = f"stop −{cents(stop)} modeled net" if stop is not None else f"entry risk {cents(ask)} plus fee"
        plans.append(f"{name}: {plan}, {risk}")
    bid_text = f"{cents(bid)} × {bid_size:g}" if bid and bid_size else "—"
    return "\n".join([
        f"SMART SCALP · PAPER BUY {side} | {ticker}",
        f"Ask {cents(ask)} × {ask_size:g} · Bid {bid_text} · Expires {hms(expires_ts)}",
        " | ".join(plans),
        LABEL,
    ])


def paper_position(title, pos, bid, bid_size, net_est, reason, seconds_left):
    _, target, stop, _ = pos["exit_policy"]
    qty = pos["qty"]
    executable = bid is not None and 0 < bid < 1 and bid_size is not None and bid_size >= qty
    quote = (f"Bid {cents(bid)} × {bid_size:g} · Est. net {money(net_est)} after modeled fees" if executable
             else f"Executable bid unavailable for {qty:g} contracts")
    if pos["book"] == "manual":
        position = f"User-reported #{pos['id']} · {pos['side']} {qty:g} @ {cents(pos['entry'])}"
        heading = f"{title} | {pos['ticker']} · informational"
        label = "NOT VALIDATED · No order is placed."
    else:
        position = (f"PAPER #{pos['id']} · {pos['side']} {qty:g} @ {cents(pos['entry'])}"
                    " · CONFIRMED PAPER FILL")
        heading = f"{title} | {pos['ticker']}"
        label = LABEL
    risk = f"−{cents(stop)} modeled net/contract" if stop is not None else "full entry plus fee"
    target_text = f" · Target +{cents(target)} net/contract" if target is not None else ""
    return "\n".join([heading, position, quote, f"Risk {risk}{target_text} · {reason} · {max(0, seconds_left)} s left", label])


def paper_closed(pos, exit_px, net, reason, hold_s):
    outcome = "WIN" if net > 0 else "LOSS" if net < 0 else "FLAT"
    return "\n".join([
        f"PAPER CLOSED | {pos['ticker']} · #{pos['id']} {pos['side']} × {pos['qty']:g}",
        f"{cents(pos['entry'])} → {cents(exit_px)} · {money(net)} net after both fees ({outcome})",
        f"{reason} · held {hold_s:.0f} s",
        LABEL,
    ])


def real_position(v):
    """YOUR confirmed position (facts from the read-only account sync) + the current state. Hard limits are
    labelled LIMIT; model-based states are labelled experimental. Never an order; you decide."""
    side, state = v["side"], v["state"]
    hard = v.get("level") == "risk"
    if state == "HOLD":
        head = f"HOLD {side} (experimental)"
    elif state == "EXIT WATCH":
        head = f"EXIT WATCH {side} — bid {cents(v.get('bid'))} ({v['reason'].split(';')[0]}" + \
            ("" if hard or "experimental" in v["reason"] else ", experimental") + ")"
    elif state in ("DATA STALE", "NO BID"):
        head = f"DATA STALE {side} — value UNKNOWN ({v['reason']})"
    else:
        head = f"{state} {side}" + (f" — bid {cents(v.get('bid'))}" if v.get("bid") is not None else "")
    left = v.get("seconds_left")
    return "\n".join([
        ("⚠️ " if hard else "🧾 ") + head,
        f"You hold {side} {v['qty']:g} @ {cents(v['avg_entry'])} (confirmed) · est {money(v.get('net_est'))}",
        f"{v['ticker']}" + ("" if left is None else f" · {left // 60}m{left % 60:02d}s left")])


def manual_notice(text):
    return f"SMART SCALP · User-reported position · informational\n{text}\nNOT VALIDATED · No order is placed."


def feed_notice(title, detail):
    return "\n".join([f"🧪 SCALP {title}", detail + (" Signals paused." if "RECOVERED" not in title else "")])


def final5_notice(text):
    return "\n".join(["🔭 SMART SCALP · FINAL 5-MINUTE OUTLOOK (research)",
                      "Separate from the MINUTE-6 FINAL opening alert. UNVALIDATED; not a buy recommendation.", text])


# ---------------------------------------------------------------------------------------------- delivery policy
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
    if n["kind"] not in cfg.get("kinds", ()):
        return "KIND_DISABLED_NOT_SENT", f"{n['kind']} disabled"
    if (
        n["kind"] in ACTIVE_MARKET_KINDS
        and n["market_opens"] is not None
        and now >= n["market_opens"] + 900
    ):
        return "EXPIRED_NOT_SENT", "market closed before delivery"
    if n["kind"] == "PAPER_BUY" and n["expires_at"] is None:
        return "EXPIRED_NOT_SENT", "paper buy has no verified expiry"
    if n["expires_at"] is not None and now > n["expires_at"] - EXPIRY_MARGIN_S:
        return "EXPIRED_NOT_SENT", f"signal expired {now - n['expires_at']:+.1f} s before delivery"
    if now - n["created_at"] > MAX_AGE_S.get(n["kind"], DEFAULT_MAX_AGE_S):
        return "STALE_NOT_SENT", f"queued {now - n['created_at']:.0f} s ago"
    wait = quiet(now, n["market_opens"], cfg.get("quiet_windows", []))
    if wait > 0:
        if n["expires_at"] is not None and now + wait > n["expires_at"] - EXPIRY_MARGIN_S:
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


def telegram_send(cfg_cred, text):
    req = Request(f"https://api.telegram.org/bot{cfg_cred['TELEGRAM_BOT_TOKEN']}/sendMessage",
                  data=urlencode({"chat_id": cfg_cred["TELEGRAM_CHAT_ID"], "text": text,
                                  "disable_web_page_preview": "true"}).encode(), method="POST")
    try:
        with urlopen(req, timeout=8) as r:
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


def sender_pass(ob, cfg, cred, now, send=telegram_send, *, clock=None):
    """One delivery pass over QUEUED notices (highest priority first). Returns list of (id, status)."""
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
        try:
            mid = send(cred, text)
            t_sent = now_ts()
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
            for id_, st in sender_pass(ob, cfg, cred, now, clock=now_ts):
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
