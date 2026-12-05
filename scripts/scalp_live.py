"""Experimental public-data alerts. The scenario tracker never represents an account fill."""
import json

import research_scalp as sc
import scalp_notify as notices

BOOK = "live-scalp-s1-v1"
HUMAN_DELAY = notices.LIVE_ENTRY_REACTION_S
LIFETIME = 5.0
TARGET, STOP, HOLD = .03, .20, 120.0


class LiveScalp:
    def __init__(self, ledger):
        self.ledger = ledger
        self.market = None
        self.scenarios = {}

    def new_market(self, market, now):
        if self.market is not None and self.market["ticker"] != market["ticker"]:
            for scenario in self.scenarios.values():
                if scenario["state"] not in ("CLOSED", "EXPIRED"):
                    self._save(now, scenario, state="EXPIRED", reason="market rolled over")
        self.market, self.scenarios = market, {}
        with self.ledger.lock:
            rows = self.ledger.db.execute(
                "SELECT side,detail FROM events WHERE book=? AND ticker=? AND kind='LIVE_SCENARIO' ORDER BY id",
                (BOOK, market["ticker"]),
            ).fetchall()
        for side, detail in rows:
            self.scenarios[side] = json.loads(detail)

    def _save(self, now, scenario, **updates):
        item = dict(scenario, **updates)
        side = item["direction"]
        self.ledger.add(now, "LIVE_SCENARIO", BOOK, self.market["ticker"], side, **item)
        self.scenarios[side] = item
        return item

    def view(self, now):
        if self.market is None or now >= self.market["closes"]:
            return {}
        out = {}
        for side, item in self.scenarios.items():
            visible = dict(item)
            if item["state"] == "ENTRY WINDOW" and now >= item["expires_at"]:
                visible["state"] = "EXPIRED"
            out[side] = visible
        return out

    def step(self, ts, row, features, eligible, queue, buy_delivered_at):
        market = self.market
        elapsed = ts - market["opens"]
        quote_at = market["opens"] + row["quote_t"]
        quote_expiry = min(quote_at + LIFETIME, market["closes"])
        fresh = quote_at <= ts < quote_expiry
        if ts >= market["closes"]:
            return
        candidates = []
        for side, (ask_key, ask_size, bid_key, bid_size) in sc.SIDES.items():
            item = self.scenarios.get(side)
            ask, bid = row[ask_key], row[bid_key]
            ask_ok = fresh and ask is not None and 0 < ask < 1 and (row[ask_size] or 0) >= 1
            bid_ok = fresh and bid is not None and 0 < bid < 1 and (row[bid_size] or 0) >= 1
            if item and item["state"] == "ENTRY WINDOW":
                if ts >= item["expires_at"]:
                    self._save(ts, item, state="EXPIRED", reason="no eligible entry inside the alert window")
                else:
                    delivered = buy_delivered_at(item["notice_key"])
                    if (delivered is not None and ask_ok and quote_at >= delivered + HUMAN_DELAY
                            and ask <= item["signal_ask"]):
                        self._save(ts, item, state="HYPOTHETICAL ENTRY", entry=ask, entry_at=quote_at)
                continue
            if item and item["state"] == "HYPOTHETICAL ENTRY":
                if ts - item["entry_at"] > HOLD + 30:
                    self._save(ts, item, state="EXPIRED", reason="no timely qualifying exit")
                    continue
                if not bid_ok or quote_at <= item["entry_at"]:
                    continue
                net = sc.exit_net(bid, item["entry"], 1.0)
                pending = item.get("exit_trigger_at")
                if pending is None:
                    reason = ("risk" if net <= -STOP else "time" if ts - item["entry_at"] >= HOLD
                              or elapsed >= sc.LAST_EXIT_S else "target" if net >= TARGET else None)
                    if reason:
                        self._save(ts, item, exit_trigger_at=ts, exit_reason=reason)
                    continue
                if quote_at < pending + HUMAN_DELAY:
                    continue
                if item["exit_reason"] == "target" and net < TARGET - 1e-9:
                    self._save(ts, item, exit_trigger_at=None, exit_reason=None)
                    continue
                self._save(ts, item, state="CLOSED", exit_bid=bid, exit_at=quote_at,
                           exit_expires_at=quote_expiry, modeled_net=net)
                queue(ts, "LIVE_SELL", "EXIT|" + item["notice_key"],
                      notices.live_sell(market["ticker"], side, bid),
                      position_id=item["notice_key"], expires_at=quote_expiry)
                continue
            if self.scenarios or not ask_ok or not bid_ok:
                continue
            # The decision uses the frozen S1 research rule with a fresh BTC reference.
            if (not sc.FIRST_DECISION_S <= elapsed <= sc.LAST_DECISION_S
                    or sc.observed_ref(row, ts - (market["opens"] + row["t"])) is None
                    or (features[side] or {}).get("fair") is None
                    or not eligible(side) or quote_expiry - ts <= HUMAN_DELAY
                    or not sc.entry_allowed([], 0, ask, 1, STOP, 1.0)[0]):
                continue
            candidates.append((side, ask))
        if len(candidates) != 1:
            return  # Abstain if both directions qualify in the same snapshot.
        side, ask = candidates[0]
        key = f"LIVE|{market['ticker']}|{side}|{ts:.6f}"
        self._save(ts, {"direction": side, "notice_key": key, "signal_ask": ask,
                        "signal_ts": ts, "quote_at": quote_at, "expires_at": quote_expiry},
                   state="ENTRY WINDOW")
        queue(ts, "LIVE_BUY", key, notices.live_buy(market["ticker"], side, ask, quote_expiry, ts),
              position_id=key, expires_at=quote_expiry)
