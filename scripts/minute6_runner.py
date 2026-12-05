"""Minute-6 research runner, driven by the three-AI alert service loop (same process, no extra service).

* Locks ONE minute-6 reading per market between opens+6:05 and opens+7:00 from information available at the
  cutoff (Coinbase candles up to the one closing at +6:00, Kalshi threshold and engine P(UP) for the SAME
  ticker from /api/state); stores it immutably (append-only triggers) and sends one Telegram research alert.
* Every poll it writes minute6_latest.json (live analytics + this market's locked reading + scoreboard) that
  the dashboard reads through /api/minute6. The scoreboard uses official settlements from /api/market-history.
Never trades, never touches the opening calls or their scoreboard.
"""
import json
import os
import sqlite3
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from src.signals_display import first6 as f6
from src.signals_display import minute6 as m6

import scoreboard7

CANDLES_URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=60"
FEE_RATE, SLIPPAGE = 0.07, 0.01
HISTORY_REFRESH_S = 600
SCOREBOARD7_REFRESH_S = 60.0


def fetch_candles():                   # public Coinbase endpoint: ~2.5 min behind, so only a fallback
    req = Request(CANDLES_URL, headers={"User-Agent": "kalshi-signals-research/1.0"})
    with urlopen(req, timeout=10) as r:
        return json.loads(r.read())       # [time, low, high, open, close, volume], newest first


def merge_bars(minute_bars, bars_15s):
    """One-minute candles in Coinbase layout from the server's own Coinbase feeds: /api/signal-chart minute
    bars (history) with each minute's close taken from the final 15-second trade bar that starts at minute+45
    (the last trade of that minute, available ~7 s after the minute ends). Only complete minutes are returned."""
    by = {}
    for b in minute_bars or []:
        t = int(b["start"])
        by[t] = [t, float(b["low"]), float(b["high"]), float(b["open"]), float(b["close"]), float(b.get("volume") or 0)]
    groups = {}
    for b in bars_15s or []:
        groups.setdefault(int(b["start"]) // 60 * 60, []).append(b)
    for t, bs in groups.items():
        bs.sort(key=lambda b: b["start"])
        if int(bs[-1]["start"]) != t + 45:
            continue                       # minute not finished (its last 15 s bar is not final yet)
        lo, hi = min(float(b["low"]) for b in bs), max(float(b["high"]) for b in bs)
        vol = sum(float(b.get("volume") or 0) for b in bs)
        if t in by:
            by[t][4] = float(bs[-1]["close"])
        elif len(bs) == 4:
            by[t] = [t, lo, hi, float(bs[0]["open"]), float(bs[-1]["close"]), vol]
    return sorted(by.values(), key=lambda c: -c[0])


def server_candles(fetch):
    return merge_bars(fetch("/api/signal-chart").get("bars"), fetch("/api/live-chart").get("bars"))


def wilson(k, n, z=1.96):
    if not n:
        return [None, None]
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [c - h, c + h]


class Minute6Runner:
    def __init__(self, db_path, out_path, send, cfg, candles=fetch_candles, history=None, log=print):
        self.db = sqlite3.connect(db_path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS minute6(ticker TEXT PRIMARY KEY, opens_at TEXT, closes_at TEXT, locked_at TEXT,
                cutoff TEXT, threshold REAL, price REAL, direction TEXT, components_agree INTEGER, reason TEXT,
                a_p_up REAL, a_dir TEXT, b_score REAL, b_dir TEXT, c_p_up REAL, c_dir TEXT,
                up_ask REAL, down_ask REAL, up_bid REAL, down_bid REAL, payload TEXT);
            CREATE TABLE IF NOT EXISTS minute6_deliveries(id INTEGER PRIMARY KEY, ticker TEXT, at TEXT, status TEXT,
                message_id INTEGER, error TEXT);
            CREATE TRIGGER IF NOT EXISTS minute6_immutable BEFORE UPDATE ON minute6
                BEGIN SELECT RAISE(ABORT, 'minute-6 readings are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS minute6_no_delete BEFORE DELETE ON minute6
                BEGIN SELECT RAISE(ABORT, 'minute-6 readings are immutable'); END;
            CREATE TABLE IF NOT EXISTS minute6_outcomes(ticker TEXT PRIMARY KEY, outcome TEXT, seen_at TEXT);
            CREATE TRIGGER IF NOT EXISTS minute6_outcomes_immutable BEFORE UPDATE ON minute6_outcomes
                BEGIN SELECT RAISE(ABORT, 'outcomes are immutable'); END;
            CREATE TABLE IF NOT EXISTS first6(ticker TEXT PRIMARY KEY, opens_at TEXT, locked_at TEXT, p_up REAL,
                direction TEXT, version TEXT, reference_open REAL);
            CREATE TABLE IF NOT EXISTS first6_outcomes(ticker TEXT PRIMARY KEY, opens_at TEXT, reference_open REAL,
                reference_6m REAL, outcome TEXT, recorded_at TEXT);
            CREATE TRIGGER IF NOT EXISTS first6_immutable BEFORE UPDATE ON first6
                BEGIN SELECT RAISE(ABORT, 'first-6 predictions are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS first6_no_delete BEFORE DELETE ON first6
                BEGIN SELECT RAISE(ABORT, 'first-6 predictions are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS first6_outcomes_immutable BEFORE UPDATE ON first6_outcomes
                BEGIN SELECT RAISE(ABORT, 'first-6 outcomes are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS minute6_deliveries_append BEFORE UPDATE ON minute6_deliveries
                BEGIN SELECT RAISE(ABORT, 'append-only'); END;""")
        scoreboard7.ensure_tables(self.db)
        self.out_path, self.send, self.cfg, self.candles, self.history, self.log = out_path, send, cfg, candles, history, log
        self.cache = (0.0, None)
        self.board = (0.0, None)
        self.board7 = (0.0, None)
        self.engine_seen = {}                  # ticker -> (published_at, p_up) latest at or before ENGINE_CUTOFF_S

    def _candles(self, now_mono):
        if now_mono - self.cache[0] > 12 or self.cache[1] is None:
            self.cache = (now_mono, self.candles())
        return self.cache[1]

    @staticmethod
    def _market(state):
        pe = (state or {}).get("prediction_engine") or {}
        ticker, closes = pe.get("ticker"), scoreboard7._ts(pe.get("closes_at"))
        if not ticker or not closes:
            return None
        return {"ticker": ticker, "opens": closes - timedelta(minutes=15), "closes": closes,
                "threshold": pe.get("threshold"), "engine_up": pe.get("up"), "engine_at": scoreboard7._ts(pe.get("updated_at"))}

    @staticmethod
    def _quotes(state, ticker):
        sm = (state or {}).get("scalping_monitor") or {}
        if sm.get("ticker") != ticker:
            return {}
        s = sm.get("sides") or {}
        return {"up_ask": (s.get("up") or {}).get("ask"), "up_bid": (s.get("up") or {}).get("bid"),
                "down_ask": (s.get("down") or {}).get("ask"), "down_bid": (s.get("down") or {}).get("bid")}

    def remember_engine(self, m, now):
        """Keep the latest engine P(UP) published and observed by the learned-component cutoff."""
        at, up = m.get("engine_at"), m.get("engine_up")
        if at is None or not m6.valid_probability(up):
            return
        if m["opens"] <= at <= now <= m["opens"] + timedelta(seconds=m6.ENGINE_CUTOFF_S):
            prev = self.engine_seen.get(m["ticker"])
            if prev is None or at >= prev[0]:
                self.engine_seen[m["ticker"]] = (at, float(up))
        if len(self.engine_seen) > 16:
            self.engine_seen.pop(next(iter(self.engine_seen)))

    def maybe_lock(self, state, now, now_mono):
        m = self._market(state)
        if not m:
            return "NO MARKET"
        self.remember_engine(m, now)
        since = (now - m["opens"]).total_seconds()
        if not m6.DECISION_AT_S + 5 <= since <= m6.DECISION_LATEST_S:
            return "OUTSIDE WINDOW"
        if self.db.execute("SELECT 1 FROM minute6 WHERE ticker=?", (m["ticker"],)).fetchone():
            return "ALREADY LOCKED"
        thr = m["threshold"] if isinstance(m["threshold"], (int, float)) and m["threshold"] > 0 else None
        try:                                   # fresh fetch: the candle closing at +6:00 is published a few seconds late
            self.cache = (now_mono, self.candles())
        except Exception:
            pass
        closes = m6.candles_to_closes(self.cache[1] or [], int(m["opens"].timestamp()))
        if closes is None and since < m6.DECISION_LATEST_S - 10:
            return "WAITING FOR CANDLE"        # retry next poll; lock without it only at the deadline
        a = m6.component_a(closes, thr) if closes else {"status": "INELIGIBLE", "reason": "one-minute candles missing"}
        b = m6.component_b(closes) if closes else {"status": "INELIGIBLE", "reason": "one-minute candles missing"}
        seen = self.engine_seen.get(m["ticker"])          # never an engine value published after opens + 367 s
        c = m6.component_c(seen[1] if seen else None)
        r = m6.consensus(a, b, c)
        q = self._quotes(state, m["ticker"])
        cutoff = m["opens"] + timedelta(seconds=m6.DECISION_AT_S)
        row = (m["ticker"], m["opens"].isoformat(), m["closes"].isoformat(), now.isoformat(), cutoff.isoformat(), thr,
               closes[-1] if closes else None, r["direction"], int(r["components_agree"]), r["reason"],
               a.get("p_up"), a.get("direction"), b.get("score"), b.get("direction"), c.get("p_up"), c.get("direction"),
               q.get("up_ask"), q.get("down_ask"), q.get("up_bid"), q.get("down_bid"), json.dumps(r, default=str))
        cur = self.db.execute("INSERT OR IGNORE INTO minute6 VALUES (" + ",".join("?" * 21) + ")", row)
        self.db.commit()
        if cur.rowcount != 1:
            return "ALREADY LOCKED"
        if not self.valid(r):                  # recorded, but no phone update for an invalid reading
            self.log(json.dumps({"at": now.isoformat(), "minute6": m["ticker"], "direction": r["direction"],
                                 "status": "NOT SENT (fewer than two eligible components)"}))
            return "RECORDED"
        text = self.message(m, r, q, now)
        status, mid, err = "FAILED", None, None
        for i in range(3):
            try:
                _s, body = self.send("telegram", self.cfg, text)
                if body.get("ok") and (body.get("result") or {}).get("message_id"):
                    status, mid = "SENT", body["result"]["message_id"]
                    break
                err = "telegram answered without ok/message_id"
            except Exception as exc:
                err = f"{type(exc).__name__}: {getattr(exc, 'reason', '')}"[:200]
                if type(exc).__name__ == "PolicyBlocked":   # owner policy: the four-line update is not sent
                    status = "POLICY_SUPPRESSED"
                    break
            time.sleep(2 * (i + 1))
        self.db.execute("INSERT INTO minute6_deliveries(ticker, at, status, message_id, error) VALUES (?,?,?,?,?)",
                        (m["ticker"], datetime.now(timezone.utc).isoformat(), status, mid, err))
        self.db.commit()
        self.log(json.dumps({"at": now.isoformat(), "minute6": m["ticker"], "direction": r["direction"],
                             "status": status, "message_id": mid, "error": err}))
        return status

    @staticmethod
    def valid(r):
        return r.get("eligible", 0) >= 2 and r.get("direction") in ("UP", "DOWN", "WAIT")

    def message(self, m, r, q, now):
        """Same four lines as the dashboard: the three locked opening calls of THIS market, then minute-6."""
        from src.signals_display import four_lines
        o = self.db.execute("SELECT live, live_up, challenger, challenger_up, combined, combined_up FROM openings "
                            "WHERE ticker=?", (m["ticker"],)).fetchone() if self._has_openings() else None
        o = o or (None,) * 6
        body = four_lines.lines((o[0], o[1]), (o[2], o[3]), (o[4], o[5]),
                                minute6=(r["direction"], r["consensus_p_up_average"], q))
        head = [f"{m['ticker']} · minute-6 update · expires {m['closes'].strftime('%H:%M UTC')}"]
        try:
            from src.signals_display import orderflow_context
            flow = orderflow_context.line(orderflow_context.load())
        except Exception:
            flow = "ORDER FLOW (context, not a prediction): UNAVAILABLE"
        return "\n".join(head + body + [flow, four_lines.FOOTER])

    def _has_openings(self):
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE name='openings'").fetchone() is not None

    def scoreboard7(self, now, now_mono=None):
        """Seven-day test of all four predictions (scripts/scoreboard7.py); NOT STARTED until the window file exists."""
        path = Path(self.out_path).with_name("score_window.json")
        if not path.exists():
            return {"status": "NOT STARTED"}
        now_mono = time.monotonic() if now_mono is None else now_mono
        cached_at, cached = self.board7
        if cached is not None and 0 <= now_mono - cached_at < SCOREBOARD7_REFRESH_S:
            window = cached["window"]
            start, end = scoreboard7._ts(window["start"]), scoreboard7._ts(window["end"])
            elapsed = min(max((now - start).total_seconds() / 3600, 0), window["hours"])
            return {**cached, "window": {**window, "elapsed_hours": round(elapsed, 2), "complete": now >= end}}
        try:
            scoreboard7.ensure_tables(self.db)
            result = {"status": "RUNNING", **scoreboard7.compute(self.db, json.loads(path.read_text()), now)}
            self.board7 = (now_mono, result)
            return result
        except Exception as exc:
            return {"status": "UNAVAILABLE", "reason": type(exc).__name__}

    def _history_pages(self, pages):
        try:
            return self.history(pages=pages)
        except TypeError:                      # simple callables (tests) take no arguments
            return self.history()

    def scoreboard(self, now_mono):
        if self.history is None:
            return None
        # /api/market-history costs the server ~5 s CPU per page, so refresh only every HISTORY_REFRESH_S
        # (settlements arrive every 15 min); the first refresh after a restart backfills 3 pages, later ones 1.
        if now_mono - self.board[0] < HISTORY_REFRESH_S and self.board[1] is not None:
            return self.board[1]
        try:                                   # keep official settlements locally: the API pages only recent markets
            markets = (self._history_pages(3 if self.board[1] is None else 1) or {}).get("markets", [])
            scoreboard7.ensure_tables(self.db)
            scoreboard7.record_outcomes(self.db, markets)
        except Exception as exc:                # logged, never fatal: the scoreboard just keeps its last state
            self.log(json.dumps({"scoreboard_refresh_error": f"{type(exc).__name__}: {exc}"[:200]}))
        out = dict(self.db.execute("""SELECT ticker, outcome FROM minute6_outcomes
            WHERE ticker NOT IN (SELECT ticker FROM official_outcome_conflicts)"""))
        rows = self.db.execute("SELECT ticker, direction, price, threshold, up_ask, down_ask FROM minute6").fetchall()
        settled = [(t, d, p, th, ua, da, out[t]) for t, d, p, th, ua, da in rows if t in out]
        y = lambda v: 1 if v == "UP" else 0
        calls = [s for s in settled if s[1] in ("UP", "DOWN")]
        k = sum((s[1] == "UP") == (y(s[6]) == 1) for s in calls)
        base = [s for s in settled if s[2] and s[3]]
        kb = sum((s[2] > s[3]) == (y(s[6]) == 1) for s in base)
        evs = []
        for s in calls:
            price = s[4] if s[1] == "UP" else s[5]
            if isinstance(price, (int, float)) and 0 < price < 1:
                win = (s[1] == "UP") == (y(s[6]) == 1)
                evs.append((1 if win else 0) - price - FEE_RATE * price * (1 - price) - SLIPPAGE)
        board = {"locked": len(rows), "settled": len(settled), "up": sum(s[1] == "UP" for s in settled),
                 "down": sum(s[1] == "DOWN" for s in settled), "wait": sum(s[1] == "WAIT" for s in settled),
                 "calls": len(calls), "correct": k, "accuracy": k / len(calls) if calls else None,
                 "accuracy_ci95": wilson(k, len(calls)), "coverage": len(calls) / len(settled) if settled else None,
                 "price_vs_threshold_baseline": {"n": len(base), "correct": kb},
                 "est_net_per_contract_at_lock_ask": (sum(evs) / len(evs)) if evs else None, "priced_calls": len(evs),
                 "scope": "Prospective minute-6 research ledger from deployment; official Kalshi settlements; separate from minute-0"}
        self.board = (now_mono, board)
        return board

    def write_latest(self, state, now, now_mono):
        m = self._market(state)
        out = {"label": m6.LABEL, "generated_at": now.isoformat(), "status": "WAITING"}
        if m:
            out.update(ticker=m["ticker"], opens_at=m["opens"].isoformat(), closes_at=m["closes"].isoformat(),
                       lock_at=(m["opens"] + timedelta(seconds=m6.DECISION_AT_S)).isoformat())
            try:
                cs = [c for c in self._candles(now_mono) if int(c[0]) + 60 <= now.timestamp()]   # complete minutes only
                thr = m["threshold"] if isinstance(m["threshold"], (int, float)) else None
                out["analytics"] = m6.analytics(cs, thr, now.timestamp(), m["closes"].timestamp())
            except Exception as exc:
                out["analytics"] = {"status": "UNAVAILABLE", "reason": type(exc).__name__}
            row = self.db.execute("SELECT locked_at, direction, components_agree, reason, payload FROM minute6 WHERE ticker=?",
                                  (m["ticker"],)).fetchone()
            if row:
                reading = json.loads(row[4])
                out.update(status="LOCKED", locked_at=row[0], direction=row[1], components_agree=bool(row[2]),
                           reason=row[3], reading=reading, valid=self.valid(reading))
                from src.signals_display import four_lines
                if out["valid"]:
                    q = dict(zip(("up_ask", "down_ask"), self.db.execute(
                        "SELECT up_ask, down_ask FROM minute6 WHERE ticker=?", (m["ticker"],)).fetchone()))
                    out["line"] = four_lines.minute6_line(row[1], reading.get("consensus_p_up_average"), q)
                else:
                    out["line"] = four_lines.UNAVAILABLE
            else:
                from src.signals_display import four_lines
                pending = now < m["opens"] + timedelta(seconds=m6.DECISION_LATEST_S)
                out["status"] = "WAITING FOR MINUTE 6" if pending \
                    else "NO READING (service was not running at minute 6; nothing substituted)"
                out["line"] = four_lines.PENDING if pending else four_lines.UNAVAILABLE
        out["scoreboard"] = self.scoreboard(now_mono)
        out["scoreboard7"] = self.scoreboard7(now, now_mono)
        tmp = self.out_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(out, f, default=str)
        os.replace(tmp, self.out_path)
        return out

    def first6_step(self, state, now, now_mono):
        """FIRST 6 MIN shadow AI: lock once between opens+10 s and opens+90 s from closes ending at the open;
        record the six-minute reference outcome once the candle ending at opens+6:00 exists. Never sends."""
        m = self._market(state)
        if not m:
            return "NO MARKET"
        o = int(m["opens"].timestamp())
        since = (now - m["opens"]).total_seconds()
        status = "IDLE"
        if 10 <= since <= 90 and not self.db.execute("SELECT 1 FROM first6 WHERE ticker=?", (m["ticker"],)).fetchone():
            closes = f6.closes_to_open(self._candles(now_mono) or [], o)
            if closes is None:
                try:                           # the minute ending at the open is final ~7 s after it
                    self.cache = (now_mono, self.candles())
                except Exception:
                    pass
                closes = f6.closes_to_open(self.cache[1] or [], o)
            r = f6.predict(closes) if closes else None
            if r:
                self.db.execute("INSERT OR IGNORE INTO first6 VALUES (?,?,?,?,?,?,?)",
                                (m["ticker"], m["opens"].isoformat(), now.isoformat(), r["p_up"], r["direction"],
                                 r["version"], r["reference_open"]))
                self.db.commit()
                status = "LOCKED"
        for t, opens_at, ref0 in self.db.execute(
                "SELECT ticker, opens_at, reference_open FROM first6 WHERE ticker NOT IN (SELECT ticker FROM first6_outcomes)").fetchall():
            opened = scoreboard7._ts(opens_at)
            if opened is None or opened.timestamp() % 900 != 0 or not f6.valid_reference(ref0):
                continue
            ot = int(opened.timestamp())
            if now.timestamp() < ot + 367:
                continue
            ref6 = f6.reference_at(self._candles(now_mono) or [], ot)
            if ref6 is None:
                continue
            outcome = "UP" if ref6 > ref0 else "DOWN" if ref6 < ref0 else "FLAT"
            self.db.execute("INSERT OR IGNORE INTO first6_outcomes VALUES (?,?,?,?,?,?)",
                            (t, opens_at, ref0, ref6, outcome, now.isoformat()))
            self.db.commit()
        return status

    def step(self, state, now=None, now_mono=None):
        now = now or datetime.now(timezone.utc)
        now_mono = time.monotonic() if now_mono is None else now_mono
        try:
            self.first6_step(state, now, now_mono)
        except Exception as exc:               # shadow model: never blocks the four existing predictions
            self.log(json.dumps({"first6_error": f"{type(exc).__name__}: {exc}"[:200]}))
        status = self.maybe_lock(state, now, now_mono)
        self.write_latest(state, now, now_mono)
        return status
