"""Telegram alert with the frozen opening calls of LIVE AI, CHALLENGER AI (v4) and their EXPERIMENTAL CONSENSUS,
one message per market opening (supervised service: deploy/oracle/kalshi-dual-ai-alerts.service).

Runs beside the server (never inside it) and reads only the read-only HTTP API on 127.0.0.1:8768, so it holds
no journal file open and cannot change the live call, the existing alerts, the model, records or orders.
It reuses the existing Telegram bot and chat via phone_alerts.load_config / send (no new credentials).

Rules:
  * a message is sent only for a genuine frozen opening: the challenger endpoint and /api/state must name the
    SAME ticker, the challenger's reproduced live P(UP) must equal the state's live P(UP), the record must be
    generated within GENERATED_MAX_S of the open, and the market must still have > OUTCOME_GUARD_S to run;
  * if the challenger is unavailable for a genuine live call, the message says so (nothing is substituted);
  * one message per ticker: claimed in a local SQLite table (PRIMARY KEY ticker) before sending;
  * the consensus is computed once from the two frozen calls and stored immutably (append-only triggers);
  * --hours 0 runs until stopped (the service); otherwise the run ends by itself after --hours.

  python scripts/dual_ai_alerts.py --release /home/opc/kalshi-preview-repair-<sha7> --db ~/dual-ai-alerts/sent.sqlite3
"""
import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import telegram_policy  # noqa: E402  - the authoritative notification policy (owner, 2026-12-02)

FIRST6_SEND_WINDOW_S = 120        # a FIRST 6 MIN notice older than this after the open is never sent (stale)
FIRST6_CONF_MIN_N = 30            # measured confidence needs at least this many settled calls in the bin

BASE = "http://127.0.0.1:8768"
THRESHOLD = 0.55
GENERATED_MAX_S = 150          # opening record must be made within 150 s of the market open
CHALLENGER_WAIT_S = 90         # how long after the open to wait for the challenger before reporting it unavailable
OUTCOME_GUARD_S = 60           # never send in the last minute of a market
LABEL = "CHALLENGER and COMBINED are EXPERIMENTAL and NOT VALIDATED (research only). LIVE AI is the official call."
COMBINED_LABEL = "EXPERIMENTAL CONSENSUS - NOT VALIDATED (average of two AIs, not a calibrated probability or a third model)"


def _ts(v):
    return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None


def direction(p):
    if not isinstance(p, (int, float)):
        return None
    return "UP" if p >= THRESHOLD else "DOWN" if p <= 1 - THRESHOLD else "WAIT"


def combine(live_up, challenger_up):
    """(consensus P(UP), direction). UP/DOWN only when both AIs independently call it and the average agrees."""
    c = (live_up + challenger_up) / 2
    if live_up >= THRESHOLD and challenger_up >= THRESHOLD and c >= THRESHOLD:
        return c, "UP"
    if live_up <= 1 - THRESHOLD and challenger_up <= 1 - THRESHOLD and c <= 1 - THRESHOLD:
        return c, "DOWN"
    return c, "WAIT"


def fetch_json(path, base=BASE):
    with urlopen(base + path, timeout=10) as r:
        return json.loads(r.read())


def opening(state, challenger, now):
    """Return (kind, details): kind in READY, CHALLENGER_UNAVAILABLE, WAITING, SKIP."""
    initial = ((state or {}).get("prediction_engine") or {}).get("initial") or {}
    ticker, live = initial.get("ticker"), initial.get("up")
    generated, closes = _ts(initial.get("generated_at")), _ts(initial.get("closes_at") or (challenger or {}).get("closes_at"))
    if not ticker or not isinstance(live, (int, float)) or not generated or not closes:
        return "SKIP", {"reason": "no frozen live opening call"}
    opens = closes - timedelta(minutes=15)
    if not timedelta(0) <= generated - opens <= timedelta(seconds=GENERATED_MAX_S):
        return "SKIP", {"ticker": ticker, "reason": "live record not made at the open"}
    if now >= closes - timedelta(seconds=OUTCOME_GUARD_S):
        return "SKIP", {"ticker": ticker, "reason": "too close to settlement"}
    d = {"ticker": ticker, "opens": opens, "closes": closes, "generated": generated,
         "live_up": float(live), "live": direction(live)}
    ch = challenger or {}
    same = ch.get("ticker") == ticker and isinstance(ch.get("live_up"), (int, float)) \
        and abs(ch["live_up"] - live) < 1e-9 and _ts(ch.get("generated_from")) == generated
    if ch.get("status") == "READY" and same and isinstance(ch.get("up"), (int, float)):
        cp, cd = combine(float(live), float(ch["up"]))
        return "READY", {**d, "challenger_up": float(ch["up"]), "challenger": direction(ch["up"]),
                         "combined_up": cp, "combined": cd}
    if now - opens < timedelta(seconds=CHALLENGER_WAIT_S):
        return "WAITING", d
    reason = ch.get("reason") or ("challenger is for a different market" if ch.get("ticker") != ticker
                                  else f"challenger status {ch.get('status')}")
    return "CHALLENGER_UNAVAILABLE", {**d, "challenger_reason": str(reason)[:120]}


def orderflow_line():
    """Labelled order-flow context (never a prediction); UNAVAILABLE when the collector data is stale."""
    try:
        from src.signals_display import orderflow_context
        return orderflow_context.line(orderflow_context.load())
    except Exception:
        return "ORDER FLOW (context, not a prediction): UNAVAILABLE"


def message(kind, d):
    """Same five-line layout as the dashboard (src/signals_display/four_lines.py) plus a labelled order-flow
    context line; minute-6 comes later."""
    from src.signals_display import four_lines
    ready = kind == "READY"
    body = four_lines.lines(live=(d["live"], d["live_up"]),
                            challenger=(d["challenger"], d["challenger_up"]) if ready else (None, None),
                            combined=(d["combined"], d["combined_up"]) if ready else (None, None))
    head = [f"{d['ticker']} · locked at open · expires {d['closes'].strftime('%H:%M UTC')}"]
    return "\n".join(head + body + [orderflow_line(), four_lines.FOOTER])


class Ledger:
    """openings: one immutable row per ticker (the frozen calls and consensus); deliveries: append-only log."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS openings(ticker TEXT PRIMARY KEY, opens_at TEXT, closes_at TEXT,
                generated_at TEXT, claimed_at TEXT, kind TEXT, live TEXT, live_up REAL, challenger TEXT,
                challenger_up REAL, combined TEXT, combined_up REAL, text TEXT);
            CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY, ticker TEXT, at TEXT, status TEXT,
                message_id INTEGER, error TEXT);
            CREATE TRIGGER IF NOT EXISTS openings_immutable BEFORE UPDATE ON openings
                BEGIN SELECT RAISE(ABORT, 'opening calls are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS openings_no_delete BEFORE DELETE ON openings
                BEGIN SELECT RAISE(ABORT, 'opening calls are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS deliveries_append_only BEFORE UPDATE ON deliveries
                BEGIN SELECT RAISE(ABORT, 'delivery log is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS deliveries_no_delete BEFORE DELETE ON deliveries
                BEGIN SELECT RAISE(ABORT, 'delivery log is append-only'); END;""")
        self.db.commit()

    def _legacy(self, ticker):            # the time-boxed run's table: never resend a market it already sent
        try:
            return self.db.execute("SELECT 1 FROM sent WHERE ticker=?", (ticker,)).fetchone() is not None
        except sqlite3.OperationalError:
            return False

    def claim(self, kind, d, text, now):
        if self._legacy(d["ticker"]):
            return False
        cur = self.db.execute("INSERT OR IGNORE INTO openings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (d["ticker"], d["opens"].isoformat(), d["closes"].isoformat(), d["generated"].isoformat(),
                               now.isoformat(), kind, d["live"], d["live_up"], d.get("challenger"),
                               d.get("challenger_up"), d.get("combined"), d.get("combined_up"), text))
        self.db.commit()
        return cur.rowcount == 1

    def result(self, ticker, status, message_id=None, error=None, now=None):
        self.db.execute("INSERT INTO deliveries(ticker, at, status, message_id, error) VALUES (?,?,?,?,?)",
                        (ticker, (now or datetime.now(timezone.utc)).isoformat(), status, message_id, error))
        self.db.commit()


def deliver(send, cfg, text, attempts=3, sleep=time.sleep):
    last = None
    for i in range(attempts):
        try:
            _status, body = send("telegram", cfg, text)
            if body.get("ok") and (body.get("result") or {}).get("message_id"):
                return "SENT", body["result"]["message_id"], None
            last = "telegram answered without ok/message_id"
        except PolicyBlocked:
            raise                                      # policy refusals are final, never retried
        except Exception as exc:                       # never log credentials: type and provider reason only
            last = f"{type(exc).__name__}: {getattr(exc, 'reason', '')}"[:200]
        sleep(2 * (i + 1))
    return "FAILED", None, last


def step(ledger, send, cfg, state, challenger, now, log=print):
    kind, d = opening(state, challenger, now)
    if kind in ("SKIP", "WAITING"):
        return kind
    text = message(kind, d)
    if not ledger.claim(kind, d, text, now):
        return "DUPLICATE"
    try:                                       # model version per opening, so results can be split by version
        model = (((state or {}).get("prediction_engine") or {}).get("initial") or {}).get("model")
        ledger.db.execute("CREATE TABLE IF NOT EXISTS opening_models(ticker TEXT PRIMARY KEY, model TEXT, recorded_at TEXT)")
        ledger.db.execute("INSERT OR IGNORE INTO opening_models VALUES (?,?,?)",
                          (d["ticker"], json.dumps(model, default=str)[:300], now.isoformat()))
        ledger.db.commit()
    except Exception:
        pass
    # Owner policy 2026-12-02: the combined-AI opening message is no longer sent; the frozen calls are still
    # recorded above (dashboard, scoreboards and accuracy tracking unchanged).
    status, mid, err = "POLICY_SUPPRESSED", None, "legacy opening message retired (telegram_policy)"
    ledger.result(d["ticker"], status, mid, err)
    log(json.dumps({"at": now.isoformat(), "ticker": d["ticker"], "kind": kind, "status": status,
                    "message_id": mid, "error": err}))
    return status


class PolicyBlocked(Exception):
    pass


def policy_send(raw):
    """Wrap a sender: a text the policy refuses raises PolicyBlocked and is never sent."""
    def send(channel, cfg, text, kind=None):
        ok, why = telegram_policy.check(kind or _kind_of(text), text)
        if not ok:
            raise PolicyBlocked(why)
        return raw(channel, cfg, text)
    return send


def _kind_of(text):
    head = (text or "").split("\n", 1)[0]
    for key, kind in (("FIRST 6 MIN — ", "PRED_FIRST6"), ("FINAL 5 MIN — ", "PRED_FINAL5"),
                      ("BUY SIGNAL — ", "PRED_BUY"), ("SELL SIGNAL — ", "PRED_SELL")):
        if head.startswith(key):
            return kind
    if head.startswith("8768 WATCHDOG"):
        return "WATCHDOG"
    return "LEGACY"


def first6_confidence(db, p_up, version):
    """Measured hit rate of past settled FIRST 6 MIN calls of this model version in the same confidence bin."""
    c = max(p_up, 1 - p_up)
    lo = min(int(c * 20) / 20, 0.95)
    rows = db.execute("SELECT f.direction, o.outcome FROM first6 f JOIN first6_outcomes o USING(ticker) WHERE f.version=? "
                      "AND f.direction IN ('UP','DOWN') AND o.outcome IN ('UP','DOWN') AND "
                      "MAX(f.p_up, 1 - f.p_up) >= ? AND MAX(f.p_up, 1 - f.p_up) < ?", (version, lo, lo + 0.05)).fetchall()
    if len(rows) < FIRST6_CONF_MIN_N:
        return "not calibrated"
    return f"{round(100 * sum(d == o for d, o in rows) / len(rows))}%"


def first6_notify(db, send, cfg, now, log=print, tz="America/Denver"):
    """Send the owner's three-line FIRST 6 MIN notice for a freshly locked FIRST 6 MIN prediction (once per market)."""
    from zoneinfo import ZoneInfo
    db.execute("CREATE TABLE IF NOT EXISTS first6_deliveries(ticker TEXT PRIMARY KEY, at TEXT, status TEXT, "
               "message_id INTEGER, error TEXT, text TEXT)")
    sent = 0
    for ticker, opens_at, p_up, direction, version in db.execute(
            "SELECT ticker, opens_at, p_up, direction, version FROM first6 WHERE ticker NOT IN "
            "(SELECT ticker FROM first6_deliveries)").fetchall():
        opened = datetime.fromisoformat(opens_at)
        age = (now - opened).total_seconds()
        if not 0 <= age <= FIRST6_SEND_WINDOW_S:
            db.execute("INSERT OR IGNORE INTO first6_deliveries VALUES (?,?,?,?,?,?)",
                       (ticker, now.isoformat(), "STALE_NOT_SENT", None, f"{age:.0f} s after the open", None))
            continue
        conf = "none" if direction not in ("UP", "DOWN") else first6_confidence(db, p_up, version)
        text = (f"FIRST 6 MIN — {telegram_policy.hm(opened.astimezone(ZoneInfo(tz)))}\n"
                f"{telegram_policy.DIRECTION[direction if direction in ('UP', 'DOWN') else 'WAIT']}\nConfidence: {conf}")
        if db.execute("INSERT OR IGNORE INTO first6_deliveries VALUES (?,?,?,?,?,?)",
                      (ticker, now.isoformat(), "SENDING", None, None, text)).rowcount != 1:
            continue                                 # claimed BEFORE sending: never delivered twice
        db.commit()
        try:
            status, mid, err = deliver(lambda ch, c, t: send(ch, c, t, kind="PRED_FIRST6"), cfg, text, attempts=2)
        except PolicyBlocked as exc:
            status, mid, err = "POLICY_BLOCKED", None, str(exc)
        db.execute("UPDATE first6_deliveries SET status=?, message_id=?, error=? WHERE ticker=?", (status, mid, err, ticker))
        db.execute("INSERT INTO first6_deliveries_log(ticker, at, status, message_id, error) VALUES (?,?,?,?,?)",
                   (ticker, datetime.now(timezone.utc).isoformat(), status, mid, err))
        db.execute("INSERT INTO deliveries(ticker, at, status, message_id, error) VALUES (?,?,?,?,?)",
                   (ticker, datetime.now(timezone.utc).isoformat(), status, mid, err))
        db.commit()
        log(json.dumps({"at": now.isoformat(), "first6": ticker, "status": status, "message_id": mid, "error": err}))
        sent += status == "SENT"
    db.commit()
    return sent


def market_history(pages=3, fetch=None):
    """Recent settled markets from the read-only API, following its cursor (3 pages ~ 15 h, enough to ride out
    a service restart)."""
    from urllib.parse import urlencode
    fetch = fetch or fetch_json
    markets, query = [], ""
    for _ in range(pages):
        try:
            d = fetch("/api/market-history" + query)
        except Exception:
            break
        markets += d.get("markets") or []
        p = d.get("pagination") or {}
        if not p.get("has_more") or not p.get("next_before_close"):
            break
        query = "?" + urlencode({"before_close": p["next_before_close"], "before_ticker": p.get("next_before_ticker") or ""})
    return {"markets": markets}


KALSHI_SETTLED = ("https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXBTC15M&status=settled"
                  "&limit={limit}")


def _kalshi_fetch(url):
    from urllib.request import Request
    with urlopen(Request(url, headers={"User-Agent": "kalshi-readonly-outcomes/1", "Accept": "application/json"}),
                 timeout=10) as r:
        return json.loads(r.read())


def official_history(pages=1, fetch=None):
    """Official KXBTC15M results straight from Kalshi's public read-only market list (one request).

    Same shape as /api/market-history so scoreboard7.record_outcomes can store it. Since 2026-12-02 the 8768
    /api/market-history page takes ~56 s on the saturated core (client timeout 10 s), so no settlement had been
    recorded (minute-6, combined scoreboard and the 8770 FINAL 5 MIN score all read these tables). A result counts
    only when Kalshi reports the market settled/finalized with result yes/no and a 15-minute open..close span;
    yes = UP (BTC above the target price at close). Disagreement with any other source is kept as a conflict by
    record_outcomes and excluded from scoring."""
    d = (fetch or _kalshi_fetch)(KALSHI_SETTLED.format(limit=min(1000, 100 * max(1, int(pages)))))
    out = []
    for m in d.get("markets") or []:
        try:
            opened, closed = _ts(m["open_time"]), _ts(m["close_time"])
            ok = (m.get("status") in ("settled", "finalized") and m.get("result") in ("yes", "no")
                  and str(m.get("ticker", "")).startswith("KXBTC15M-") and closed - opened == timedelta(minutes=15))
        except (KeyError, TypeError, ValueError):
            continue
        if ok:
            out.append({"ticker": m["ticker"], "opening_at": opened.isoformat(), "closing_at": closed.isoformat(),
                        "final_outcome": "UP" if m["result"] == "yes" else "DOWN",
                        "outcome_status": "VERIFIED_OFFICIAL", "source": "kalshi-public-markets"})
    return {"markets": out}


def outcome_history(pages=1, official=None, fallback=None):
    """Official results from Kalshi first; the 8768 page only if Kalshi is unreachable."""
    try:
        got = (official or official_history)(pages=pages)
        if got.get("markets"):
            return got
    except Exception:  # noqa: BLE001 - fall back, never fatal
        pass
    return (fallback or market_history)(pages=pages)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--hours", type=float, default=0.0, help="0 = run until stopped")
    ap.add_argument("--poll", type=float, default=5.0)
    a = ap.parse_args(argv)
    sys.path.insert(0, a.release)
    from src.signals_display import phone_alerts
    cfg = phone_alerts.load_config()
    if "telegram" not in phone_alerts.channels(cfg):
        print("telegram not configured; nothing sent"); return 2
    ledger = Ledger(a.db)
    ledger.db.execute("CREATE TABLE IF NOT EXISTS first6_deliveries_log(id INTEGER PRIMARY KEY, ticker TEXT, at TEXT, "
                      "status TEXT, message_id INTEGER, error TEXT)")
    ledger.db.commit()
    send = policy_send(phone_alerts.send)           # every Telegram text from this service passes the policy
    runner = None
    try:                                           # minute-6 research rides in the same loop (one service)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from minute6_runner import Minute6Runner, server_candles
        runner = Minute6Runner(a.db, str(Path(a.db).with_name("minute6_latest.json")), send, cfg,
                               candles=lambda: server_candles(fetch_json),
                               history=outcome_history, log=lambda s: print(s, flush=True))
    except Exception as exc:
        print(json.dumps({"minute6": "disabled", "error": type(exc).__name__}), flush=True)
    end =datetime.max.replace(tzinfo=timezone.utc) if a.hours <= 0 else datetime.now(timezone.utc) + timedelta(hours=a.hours)
    print(json.dumps({"started": datetime.now(timezone.utc).isoformat(), "ends": end.isoformat()}), flush=True)
    while datetime.now(timezone.utc) < end:
        state = None
        try:
            state = fetch_json("/api/state")
            step(ledger, send, cfg, state, fetch_json("/api/challenger-opening"),
                 datetime.now(timezone.utc), log=lambda s: print(s, flush=True))
        except Exception as exc:
            print(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "error": type(exc).__name__}), flush=True)
        if runner is not None and state is not None:
            try:
                runner.step(state)
            except Exception as exc:
                print(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "minute6_error": type(exc).__name__}), flush=True)
            try:                                       # FIRST 6 MIN notice (isolated: never stops the loop)
                first6_notify(ledger.db, send, cfg, datetime.now(timezone.utc), log=lambda s: print(s, flush=True))
            except Exception as exc:
                print(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "first6_notify_error": type(exc).__name__}), flush=True)
        time.sleep(a.poll)
    print(json.dumps({"ended": datetime.now(timezone.utc).isoformat()}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
