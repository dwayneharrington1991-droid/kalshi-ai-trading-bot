"""Live BUY / SELL scalp signals with model-produced SELL targets (Engine E; experimental research stream).

Target model: the frozen empirical table research_artifacts/hznp/target_table_v1.json (sha256-pinned; built by
scripts/research_target_table.py from markets before the protected windows). For an entry at executable ask A with
L seconds left, the SELL target is A + offset where offset is the largest gain in the highest executable bid that was
reached within 5 minutes in >= 70% of training cases for that (ask band, time-left band); only bands that netted > 0
after fees in training have a target. Held-out (Dec 2 00:00-03:30Z), overlapping entries: target hit 70%, net
+1.8c (CI -16c..+14c). Simulated as INDEPENDENT one-at-a-time trades (what this class does): 15 trades, target hit
40%, net -12.6c/trade (95% CI -23c..-0.6c) — NOT profitable so far; experimental only (research_scalp_gate.py).
A multi-engine gate (momentum, chart, pressure, reversal, cross-exchange) did not improve it on held-out data.

Every engine second, for BOTH contracts:
  * BUY when NO scalp is open in this market (one at a time, never both sides), the quote is fresh, >= 315 s
    remain, the ask has size >= 1 and the table has a target for (ask, time left). The SELL is for the SAME side.
  * SELL (same side, never switched) at the executable bid (size >= 1) when the bid reaches the target
    (TARGET REACHED) or when the 5-minute window ends / the market is about to close (WINDOW ENDED).
  * After a SELL the market is free again at once: independent opportunities, no per-market cap, no fixed cooldown
    (a held-out comparison found no difference between no cooldown, 60 s and a state-change rule).
Every withheld opportunity is counted by reason (no_target, stale_quote, too_late, no_liquidity, scalp_open).
Signals only: queues text, never places orders.
"""
import hashlib
import json
from pathlib import Path

import research_scalp as sc
import telegram_policy

HERE = Path(__file__).resolve().parent
TABLE_PATH = HERE / "target_table_v1.json"
TABLE_SHA = "7f4fc157bb1b0a97fd8a13ffd245e45b6703dd4fdb1935e51708808b5d844359"
BOOK, KIND_SIGNAL, KIND_EXIT = "TARGET_SCALP_SHADOW", "SHADOW_TGT_SIGNAL", "SHADOW_TGT_EXIT"
MIN_LEFT, WINDOW_S, CLOSE_GUARD_S, MIN_NET = 315.0, 300.0, 10.0, 0.01
COOLDOWN_S = 0.0                   # replaced by one-open-scalp-per-market duplicate protection (2026-12-02)
# Owner entry-price restriction (2026-12-05), on the fresh EXECUTABLE ask of either contract (never the midpoint):
#   * > 70c: never (no exception for confidence or momentum);
#   * 66-70c: only with a positive after-fee expectancy band and real upside (MIN_UPSIDE_HIGH net at the target);
#   * 20-65c: preferred range;
#   * < 20c: only with independently VALIDATED predictive evidence; no validated low-price model exists yet, so
#     VALIDATED_BELOW_20C is False and these are withheld (reason below_20c_unvalidated).
MAX_ENTRY_ASK = telegram_policy.SCALP_MAX_BUY
PREFERRED_MAX_ASK = telegram_policy.SCALP_PREFERRED_MAX_BUY
MIN_ENTRY_ASK = telegram_policy.SCALP_MIN_BUY
MIN_UPSIDE_HIGH = telegram_policy.SCALP_HIGH_PRICE_MIN_NET
VALIDATED_BELOW_20C = telegram_policy.SCALP_VALIDATED_BELOW_MIN


def price_band(ask):
    c = round(ask * 100, 1)
    return ("1-20" if c <= 20 else "21-40" if c <= 40 else "41-50" if c <= 50 else "51-65" if c <= 65
            else "66-70" if c <= 70 else "71+")


def entry_price_reason(ask, target):
    """None if the owner's entry-price rules allow this BUY; otherwise the withheld reason."""
    if ask > MAX_ENTRY_ASK + 1e-9:
        return "above_70c_hard_max"
    if ask < MIN_ENTRY_ASK - 1e-9 and not VALIDATED_BELOW_20C:
        return "below_20c_unvalidated"
    if ask > PREFERRED_MAX_ASK + 1e-9 and (target is None or sc.exit_net(target, ask, 1.0) < MIN_UPSIDE_HIGH):
        return "66_70c_insufficient_upside"
    return None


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
            if self.open:                                         # one open scalp per market, any side
                self._why("scalp_open")
                continue
            if left < MIN_LEFT:
                self._why("too_late")
                continue
            if ts - max(self.last_exit.values(), default=-1e9) < max(COOLDOWN_S, 1.0):   # not in the exit second
                self._why("cooldown")
                continue
            ak, asz = sc.SIDES[side][0], sc.SIDES[side][1]
            ask = row[ak]
            if ask is None or row[asz] is None or row[asz] < 1:
                self._why("no_liquidity")
                continue
            if ask > MAX_ENTRY_ASK + 1e-9:                      # hard maximum before any model is consulted
                self._why("above_70c_hard_max")
                continue
            tgt = target_for(self.model, ask, left)
            if tgt is None:
                self._why("no_target")
                continue
            why = entry_price_reason(ask, tgt)
            if why is not None:
                self._why(why)
                continue
            exit_by = min(ts + WINDOW_S, market["closes"] - CLOSE_GUARD_S)
            sid = self.ledger.add(ts, KIND_SIGNAL, BOOK, market["ticker"], side, 1, ask, target=tgt, exit_by=exit_by,
                                  table_sha=TABLE_SHA, price_band=price_band(ask), label="experimental; executable ask at signal")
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
