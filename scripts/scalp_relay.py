"""TESTING BUY / SELL relay: turns shadow-scanner opportunities into the owner's three-line BUY / SELL SIGNAL
notices (heading TESTING; no engine names, no statistics). Research only: it queues text, never orders.

Rules (owner's Telegram policy):
  * at most one open TESTING position per contract side at a time (across all scanners: no duplicates);
  * at most PER_MARKET TESTING BUY notices per 15-minute market;
  * a SELL is sent only for a BUY that was actually relayed, at the executable exit bid, with an honest reason;
  * no price target is invented: the BUY says 'SELL TARGET unavailable' unless a model provides one.
Delivery is opt-in through telegram.json kinds (TESTING_BUY, TESTING_SELL); both are lowest priority, so they are
dropped first under rate limits and never delay account, risk, opening or FINAL 5 MIN notices.
"""
import scalp_notify as notify

PER_MARKET = 3


class TestingRelay:
    def __init__(self, queue, per_market=PER_MARKET, delivered=None):
        # delivered(dedup_key) -> True only if that notice actually reached Telegram (SENT); a SELL is never sent
        # for a BUY the owner did not receive (disabled, expired, rate-limited or still queued)
        self.queue, self.per_market, self.delivered = queue, per_market, delivered
        self.open = {}            # (ticker, side) -> (book, signal id)
        self.count = {}           # ticker -> BUY notices relayed

    def hook(self, book):
        return lambda kind, d: self.on_event(book, kind, d)

    def on_event(self, book, kind, d):
        key = (d["ticker"], d["side"])
        if kind == "BUY":
            if key in self.open or self.count.get(d["ticker"], 0) >= self.per_market:
                return False
            ok = self.queue(d["ts"], notify.TESTING_BUY, f"TB|{book}|{d['id']}",
                            notify.testing_buy(d["side"], d["ts"], d["ask"], d.get("target")), ticker=d["ticker"])
            if ok:
                self.open[key] = (book, d["id"])
                self.count[d["ticker"]] = self.count.get(d["ticker"], 0) + 1
            return ok
        if kind == "SELL" and self.open.get(key) == (book, d["id"]):
            del self.open[key]
            if self.delivered is not None and not self.delivered(f"TB|{book}|{d['id']}"):
                return False
            reason = d.get("reason") or "5-MIN WINDOW ENDED"
            return self.queue(d["ts"], notify.TESTING_SELL, f"TS|{book}|{d['id']}",
                              notify.testing_sell(d["side"], d["ts"], d.get("bid"), reason), ticker=d["ticker"])
        return False
