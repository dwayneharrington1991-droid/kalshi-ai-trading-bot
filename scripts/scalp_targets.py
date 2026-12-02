"""Live BUY / SELL scalp signals with model-produced SELL targets (Engine E; experimental research stream).

Target model: the frozen empirical table research_artifacts/hznp/target_table_v1.json (sha256-pinned; built by
scripts/research_target_table.py from markets before the protected windows). For an entry at executable ask A with
L seconds left, the SELL target is A + offset where offset is the largest gain in the highest executable bid that was
reached within 5 minutes in >= 70% of training cases for that (ask band, time-left band); only bands that netted > 0
after fees in training have a target. Held-out (Dec 2 00:00-03:30Z): target hit 70%, net +1.8c/signal, 95% CI
[-16c, +14c] — NOT validated as profitable.

Every engine second, for BOTH contracts:
  * BUY when the side has no open scalp, the quote is fresh, >= 315 s remain, the ask has size >= 1 and the table
    has a target for (ask, time left). The BUY names the side; the SELL target is for the SAME side.
  * SELL (same side, never switched) at the executable bid (size >= 1) when the bid reaches the target
    (TARGET REACHED) or when the 5-minute window ends / the market is about to close (WINDOW ENDED).
  * After a SELL that side is free again: multiple independent opportunities per market, no per-market cap.
Every withheld opportunity is counted by reason (no_target, stale_quote, too_late, no_liquidity, side_open).
Signals only: queues text, never places orders.
"""
import hashlib
import json
from pathlib import Path

import research_scalp as sc

HERE = Path(__file__).resolve().parent
TABLE_PATH = HERE / "target_table_v1.json"
TABLE_SHA = "7f4fc157bb1b0a97fd8a13ffd245e45b6703dd4fdb1935e51708808b5d844359"
BOOK, KIND_SIGNAL, KIND_EXIT = "TARGET_SCALP_SHADOW", "SHADOW_TGT_SIGNAL", "SHADOW_TGT_EXIT"
MIN_LEFT, WINDOW_S, CLOSE_GUARD_S, MIN_NET = 315.0, 300.0, 10.0, 0.01
COOLDOWN_S = 60.0                  # per side after an exit: no SELL immediately followed by a BUY


def load_table(path=TABLE_PATH, sha=TABLE_SHA):
    try:
        raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return None
    if hashlib.sha256(raw).hexdigest() != sha:
        return None
    return json.loads(raw)


def target_for(model, ask, left):
    if model is None or ask is None or not 0 < ask < 1:
        return None
    lb = next((i for i, (a, b) in enumerate(model["left_bands"]) if a <= left < b), None)
    if lb is None:
        return None
    t = model["table"].get(f"{int(ask * 20) * 5:02d}|{lb}")
    if not t:
        return None
    tgt = round(ask + t["offset_c"] / 100, 2)
    return tgt if tgt < 0.99 and sc.exit_net(tgt, ask, 1.0) >= MIN_NET else None


class TargetScalper:
    def __init__(self, ledger, notify=None, delivered=None, model=None):
        self.ledger, self.notify, self.delivered = ledger, notify, delivered
        self.model = model if model is not None else load_table()
        self.open = {}                   # side -> position dict (one open scalp per side)
        self.withheld = {}               # reason -> count (since start)
        self.last = {}
        self.last_exit = {}              # side -> ts of the last exit

    def _why(self, reason):
        self.withheld[reason] = self.withheld.get(reason, 0) + 1

    def restore(self):
        with self.ledger.lock:
            sig = self.ledger.db.execute("SELECT id, ts, ticker, side, price, detail FROM events WHERE book=? AND kind=?",
                                         (BOOK, KIND_SIGNAL)).fetchall()
            done = {json.loads(d or "{}").get("signal_id") for (d,) in self.ledger.db.execute(
                "SELECT detail FROM events WHERE book=? AND kind=?", (BOOK, KIND_EXIT))}
        for i, ts, tk, sd, px, d in sig:
            if i not in done:
                info = json.loads(d or "{}")
                self.open[sd] = {"id": i, "ts": ts, "ticker": tk, "side": sd, "entry": px, "target": info.get("target"),
                                 "exit_by": info.get("exit_by", ts + WINDOW_S), "notified": False}

    def _queue(self, ts, kind, key, text, ticker):
        if self.notify is None or text is None:
            return False
        try:
            return bool(self.notify(ts, kind, key, text, ticker=ticker))
        except Exception:  # noqa: BLE001 - notification problems never stop the scalper
            return False

    def _exit(self, ts, pos, bid, reason, market):
        import scalp_notify as sn
        net = round(sc.exit_net(bid, pos["entry"], 1.0), 4) if bid is not None else None
        self.ledger.add(ts, KIND_EXIT, BOOK, pos["ticker"], pos["side"], 1, bid, net=net, signal_id=pos["id"],
                        reason=reason, target=pos["target"])
        del self.open[pos["side"]]
        self.last_exit[pos["side"]] = ts
        buy_key = f"TGT|BUY|{pos['id']}"
        if self.delivered is None or self.delivered(buy_key):           # SELL only for a BUY the owner received
            self._queue(ts, sn.PRED_SELL, f"TGT|SELL|{pos['id']}", sn.pred_sell(pos["side"], ts, bid, reason),
                        pos["ticker"])

    def step(self, ts, market, row, fresh):
        import scalp_notify as sn
        if self.model is None:
            self.last = {"status": "MODEL UNAVAILABLE"}
            return
        # 1) manage open scalps (same side only)
        for side, pos in list(self.open.items()):
            bk, bsz = sc.SIDES[side][2], sc.SIDES[side][3]
            same = market is not None and pos["ticker"] == market["ticker"] and row is not None and fresh
            bid = row[bk] if same and row[bsz] is not None and row[bsz] >= 1 else None
            if bid is not None and pos["target"] is not None and bid >= pos["target"] - 1e-9:
                self._exit(ts, pos, bid, "TARGET REACHED", market)
            elif ts >= pos["exit_by"] or market is None or pos["ticker"] != (market or {}).get("ticker") \
                    or ts >= market["closes"] - CLOSE_GUARD_S:
                self._exit(ts, pos, bid, "WINDOW ENDED", market)
        if market is None or row is None:
            self.last = {"status": "NO MARKET", "open": len(self.open)}
            return
        left = market["closes"] - ts
        if not fresh:
            self._why("stale_quote")
            self.last = {"status": "DATA STALE", "open": len(self.open)}
            return
        # 2) look for new opportunities on both contracts
        for side in ("UP", "DOWN"):
            if side in self.open:
                self._why("side_open")
                continue
            if left < MIN_LEFT:
                self._why("too_late")
                continue
            if ts - self.last_exit.get(side, -1e9) < COOLDOWN_S:
                self._why("cooldown")
                continue
            ak, asz = sc.SIDES[side][0], sc.SIDES[side][1]
            ask = row[ak]
            if ask is None or row[asz] is None or row[asz] < 1:
                self._why("no_liquidity")
                continue
            tgt = target_for(self.model, ask, left)
            if tgt is None:
                self._why("no_target")
                continue
            exit_by = min(ts + WINDOW_S, market["closes"] - CLOSE_GUARD_S)
            sid = self.ledger.add(ts, KIND_SIGNAL, BOOK, market["ticker"], side, 1, ask, target=tgt, exit_by=exit_by,
                                  table_sha=TABLE_SHA, label="experimental; executable ask at signal")
            self.open[side] = {"id": sid, "ts": ts, "ticker": market["ticker"], "side": side, "entry": ask,
                               "target": tgt, "exit_by": exit_by}
            self._queue(ts, sn.PRED_BUY, f"TGT|BUY|{sid}", sn.pred_buy(side, ts, ask, tgt), market["ticker"])
        self.last = {"status": "SCANNING", "open": [{"side": p["side"], "entry": p["entry"], "target": p["target"],
                                                    "exit_in_s": int(p["exit_by"] - ts)} for p in self.open.values()],
                     "seconds_left": int(left)}

    def summary(self):
        with self.ledger.lock:
            n_sig = self.ledger.db.execute("SELECT COUNT(*) FROM events WHERE book=? AND kind=?", (BOOK, KIND_SIGNAL)).fetchone()[0]
            ex = self.ledger.db.execute("SELECT net, detail FROM events WHERE book=? AND kind=?", (BOOK, KIND_EXIT)).fetchall()
        nets = [n for n, _ in ex if n is not None]
        hits = sum(1 for _, d in ex if json.loads(d or "{}").get("reason") == "TARGET REACHED")
        return dict(self.last, signals=n_sig, closed=len(ex), scored=len(nets), wins=sum(1 for v in nets if v > 0),
                    target_hits=hits, net_total=round(sum(nets), 2) if nets else 0.0, withheld=dict(self.withheld),
                    label="experimental · frozen target-table-v1 · not validated")
