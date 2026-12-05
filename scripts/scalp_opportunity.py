"""Continuous opportunity scanners (SHADOW; research only, no alerts, no orders).

Each scanner runs a frozen, sha256-pinned model on BOTH contracts on every engine step for the whole market and
records each qualifying opportunity in the append-only ledger as a hypothetical 1-contract entry at the executable
ask at decision time, closed at the first executable bid at decision + 5 s + 300 s (both fees). Scanning never stops
after a signal or an exit: per side a 60 s cooldown and at most 3 open entries prevent duplicates, and new
independent opportunities are taken for the rest of the market while enough time remains for the 5-minute horizon.

  ToxScanner     frozen XEX-TOX (one-sided executed volume), live inputs = collector 60 s / 300 s windows
  ChartScanner   frozen XEX-CHART2 (Engine A chart features), live inputs = per-second Coinbase rows (identical code)

The offline frozen prospective tests stay authoritative; these live shadows only demonstrate the pipeline.
"""
import hashlib
import json
import math
from pathlib import Path

import research_scalp as sc

HERE = Path(__file__).resolve().parent
MODEL_PATH = HERE / "xex_tox_model.json"
MODEL_SHA = "02df9a18552e58034861bd98f2f6b1a927bc04f41f16fc872ddb1e5e330630fd"   # of the LF-normalized file
CHART2_PATH = HERE / "xex_chart2_model.json"
CHART2_SHA = "22f6b5a2ad74986f5f093402a5fe9da7c653df255bf9e9f3c203df82a7a88038"
BOOK = "XEX_TOX_SHADOW"
HORIZON_S, DELAY_S = 300.0, 5.0
COOLDOWN_S, MAX_OPEN = 60.0, 3
SIDES = ("UP", "DOWN")
WINDOWS = {"cb_vpin300": ("coinbase", "300s", 300), "kr_vpin300": ("kraken", "300s", 300),
           "cb_vpin60": ("coinbase", "60s", 60), "kr_vpin60": ("kraken", "60s", 60)}


def load_model(path=MODEL_PATH, sha=MODEL_SHA):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    raw = raw.replace(b"\r\n", b"\n")       # same digest on Windows (CRLF checkout) and Linux (LF)
    if hashlib.sha256(raw).hexdigest() != sha:
        return None
    return json.loads(raw)


def features(intel, side):
    """Signed one-sided executed-volume share per venue/window toward this contract; None when not covered."""
    sg = 1 if side == "UP" else -1
    out = {}
    venues = (intel or {}).get("venues") or {}
    for name, (venue, win, w) in WINDOWS.items():
        x = ((venues.get(venue) or {}).get("executed") or {}).get(win) or {}
        v, cov = x.get("one_sided"), x.get("covered_s")
        ok = (isinstance(v, (int, float)) and isinstance(cov, (int, float)) and cov >= 0.5 * w
              and (venues.get(venue) or {}).get("status") == "LIVE")
        out[name] = sg * v if ok else None
    return out


def predict(model, feats):
    n = len(model["features"])
    xs = [feats.get(f) for f in model["features"]]
    vec = [0.0 if v is None else float(v) for v in xs] + [1.0 if v is None else 0.0 for v in xs]
    z = model["b"]
    for i, x in enumerate(vec):
        z += model["w"][i] * (x - model["mu"][i]) / model["sd"][i]
    assert len(vec) == 2 * n
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, z))))


class ToxScanner:
    BOOK, KIND_SIGNAL, KIND_EXIT = BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT"
    MODEL_SHA = MODEL_SHA
    LABEL = "SHADOW · frozen XEX-TOX · not validated · no alerts"

    def __init__(self, ledger, model=None):
        self.ledger, self.model = ledger, model if model is not None else self.load()
        self.ticker, self.open, self.last_signal, self.recent, self.view_cache = None, [], {}, [], {}
        self.last_signal_by_ticker, self.cooldowns_restored = {}, False
        self.on_event = None      # optional callback(kind 'BUY'|'SELL', details); failures never affect scanning

    def _emit(self, kind, d):
        if self.on_event is not None:
            try:
                self.on_event(kind, d)
            except Exception:  # noqa: BLE001 - notification problems never disturb the scanner
                pass

    def load(self):
        return load_model()

    # --- model-specific hooks
    def data_ok(self, intel, ctx):
        return (intel or {}).get("status") == "LIVE"

    def probability(self, side, ts, market, intel, ctx):
        return predict(self.model, features(intel, side))

    def qualifies(self, p):
        return p > 0.5 + self.model["call_threshold"]

    def call_floor(self):
        return round(0.5 + self.model["call_threshold"], 4)

    # --- shared machinery
    def new_market(self, ticker):
        self.ticker = ticker
        if self.cooldowns_restored:
            self.last_signal = dict(self.last_signal_by_ticker.get(ticker, {}))
            return
        with self.ledger.lock:
            signals = self.ledger.db.execute(
                "SELECT side, MAX(ts) FROM events WHERE book=? AND kind=? AND ticker=? GROUP BY side",
                (self.BOOK, self.KIND_SIGNAL, ticker)).fetchall()
        self.last_signal = {side: ts for side, ts in signals
                            if side in SIDES and type(ts) in (int, float) and math.isfinite(ts)}
        if self.last_signal:
            self.last_signal_by_ticker[ticker] = dict(self.last_signal)

    def restore(self):
        """Reopen shadow entries that a restart interrupted (signal without exit), from the ledger."""
        with self.ledger.lock:
            sig = self.ledger.db.execute("SELECT id, ts, ticker, side, price, detail FROM events WHERE book=? AND "
                                         "kind=?", (self.BOOK, self.KIND_SIGNAL)).fetchall()
            done = {json.loads(d or "{}").get("signal_id") for (d,) in self.ledger.db.execute(
                "SELECT detail FROM events WHERE book=? AND kind=?", (self.BOOK, self.KIND_EXIT))}
        last_by_ticker = {}
        for _, ts, ticker, side, _, _ in sig:
            if (isinstance(ticker, str) and side in SIDES and type(ts) in (int, float)
                    and math.isfinite(ts)):
                sides = last_by_ticker.setdefault(ticker, {})
                sides[side] = max(ts, sides.get(side, -math.inf))
        self.last_signal_by_ticker = last_by_ticker
        self.cooldowns_restored = True
        self.open = [{"id": i, "ts": ts, "ticker": tk, "side": sd, "entry": px,
                      "exit_at": json.loads(d or "{}").get("exit_at", ts + DELAY_S + HORIZON_S)}
                     for i, ts, tk, sd, px, d in sig if i not in done]

    def _close(self, pos, ts, row, fresh, market):
        bid = bsz = None
        if fresh and market and pos["ticker"] == market["ticker"]:
            bid, bsz = row[sc.SIDES[pos["side"]][2]], row[sc.SIDES[pos["side"]][3]]
        if bid is not None and bsz is not None and bsz >= 1 and 0 < bid < 1:
            net = round(sc.exit_net(bid, pos["entry"], 1.0), 4)
            reason = "horizon exit at executable bid"
        else:
            bid = None
            net = round(-pos["entry"] - sc.fee(pos["entry"], 1, 1.0), 4)
            reason = "no fresh executable bid at the horizon (conservative full-loss score)"
        self.ledger.add(ts, self.KIND_EXIT, self.BOOK, pos["ticker"], pos["side"], 1, bid, net=net,
                        signal_id=pos["id"], reason=reason)
        self.recent = (self.recent + [{"side": pos["side"], "entry": pos["entry"], "exit": bid, "net": net,
                                       "closed_at": ts}])[-10:]
        self._emit("SELL", {"ts": ts, "ticker": pos["ticker"], "side": pos["side"], "id": pos["id"], "bid": bid,
                            "reason": "5-MIN WINDOW ENDED"})

    def step(self, ts, market, row, quote_fresh, intel, ctx=None):
        if self.model is None:
            self.view_cache = {"status": "MODEL UNAVAILABLE"}
            return
        for pos in [p for p in self.open if ts >= p["exit_at"]]:
            self._close(pos, ts, row, quote_fresh, market)
            self.open.remove(pos)
        if market is None or row is None or ts >= market["closes"]:
            self.view_cache = {"status": "NO MARKET"}
            return
        if not quote_fresh or not self.data_ok(intel, ctx):
            self.view_cache = {"status": "DATA STALE", "open": len(self.open)}
            return
        left = market["closes"] - ts
        probs = {}
        for side in SIDES:
            p = self.probability(side, ts, market, intel, ctx)
            probs[side] = round(p, 4)
            ask, asz = row[sc.SIDES[side][0]], row[sc.SIDES[side][1]]
            if not (self.qualifies(p) and left >= HORIZON_S + DELAY_S + 10):
                continue
            if ask is None or asz is None or asz < 1 or not 0 < ask < 1:
                continue
            if ts - self.last_signal.get(side, -1e9) < COOLDOWN_S:
                continue
            if sum(1 for o in self.open if o["side"] == side and o["ticker"] == market["ticker"]) >= MAX_OPEN:
                continue
            sid = self.ledger.add(ts, self.KIND_SIGNAL, self.BOOK, market["ticker"], side, 1, ask, p_rise=round(p, 4),
                                  call_floor=self.call_floor(), exit_at=ts + DELAY_S + HORIZON_S,
                                  model_sha=self.MODEL_SHA, label="shadow; decision ask; not validated")
            self.last_signal[side] = ts
            self.last_signal_by_ticker.setdefault(market["ticker"], {})[side] = ts
            self.open.append({"id": sid, "ts": ts, "ticker": market["ticker"], "side": side, "entry": ask,
                              "exit_at": ts + DELAY_S + HORIZON_S})
            self._emit("BUY", {"ts": ts, "ticker": market["ticker"], "side": side, "id": sid, "ask": ask})
        self.view_cache = {"status": "SCANNING", "p_bid_rise": probs, "call_above": self.call_floor(),
                           "seconds_left": int(left), "open": [{"side": o["side"], "entry": o["entry"],
                                                                "exits_in_s": int(o["exit_at"] - ts)} for o in self.open],
                           "recent": self.recent}

    def summary(self):
        with self.ledger.lock:
            n_sig = self.ledger.db.execute("SELECT COUNT(*) FROM events WHERE book=? AND kind=?",
                                           (self.BOOK, self.KIND_SIGNAL)).fetchone()[0]
            rows = self.ledger.db.execute("SELECT net, detail FROM events WHERE book=? AND kind=?",
                                          (self.BOOK, self.KIND_EXIT)).fetchall()
            entries = dict(self.ledger.db.execute(
                "SELECT id, price FROM events WHERE book=? AND kind=?", (self.BOOK, self.KIND_SIGNAL)
            ).fetchall())
        nets, unscored = [], 0
        for net, detail in rows:
            if net is not None:
                nets.append(net)
                continue
            try:
                entry = entries.get(json.loads(detail or "{}").get("signal_id"))
            except (TypeError, ValueError):
                entry = None
            if entry is None:
                unscored += 1
            else:
                nets.append(round(-entry - sc.fee(entry, 1, 1.0), 4))
        return dict(self.view_cache, signals=n_sig, closed=len(rows), scored=len(nets), unscored=unscored,
                    net_total=round(sum(nets), 2) if nets else 0.0,
                    net_per_scored=round(sum(nets) / len(nets), 4) if nets else None,
                    wins=sum(1 for v in nets if v > 0), label=self.LABEL)


class ChartScanner(ToxScanner):
    """Frozen XEX-CHART2 (Engine A): BUY when P(bid rises within 300 s) >= 0.70."""
    BOOK, KIND_SIGNAL, KIND_EXIT = "XEX_CHART2_SHADOW", "SHADOW_CHART2_SIGNAL", "SHADOW_CHART2_EXIT"
    MODEL_SHA = CHART2_SHA
    LABEL = "SHADOW · frozen XEX-CHART2 (chart features) · not validated · no alerts"
    FLOOR = 0.70

    def load(self):
        return load_model(CHART2_PATH, CHART2_SHA)

    def data_ok(self, intel, ctx):
        books = (ctx or {}).get("books") or {}
        mid = books.get(("coinbase", "mid"))
        return bool(mid and mid.t and ctx.get("now") is not None and 0 <= ctx["now"] - mid.t[-1] <= 5)

    def probability(self, side, ts, market, intel, ctx):
        import scalp_chart2
        sg = 1 if side == "UP" else -1
        feats = scalp_chart2.chart2(ctx["books"], ts, sg, market["opens"], (ctx.get("k_mom120") or {}).get(side))
        return predict(self.model, feats)

    def qualifies(self, p):
        return p >= self.FLOOR

    def call_floor(self):
        return self.FLOOR
