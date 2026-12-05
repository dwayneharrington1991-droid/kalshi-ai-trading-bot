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
    def __init__(self, queue, per_market=PER_MARKET, outbox=None, scanners=()):
        self.queue, self.per_market, self.outbox = queue, per_market, outbox
        self.open = {}            # (ticker, side) -> {(book, signal id): relayed}
        self.count = {}           # ticker -> BUY notices queued, restored from the durable outbox
        self.restore(outbox, scanners)

    def hook(self, book):
        return lambda kind, d: self.on_event(book, kind, d)

    def restore(self, outbox, scanners):
        if outbox is not None:
            for ticker, count in outbox.db.execute(
                    "SELECT ticker, COUNT(*) FROM notices WHERE kind=? AND dedup_key LIKE 'TB|%' "
                    "AND ticker IS NOT NULL GROUP BY ticker", (notify.TESTING_BUY,)):
                self.count[ticker] = count
            delivered = {key for (key,) in outbox.db.execute(
                "SELECT dedup_key FROM notices WHERE kind=? AND status='SENT' AND dedup_key LIKE 'TB|%'",
                (notify.TESTING_BUY,))}
        else:
            delivered = set()

        for scanner in scanners:
            for position in scanner.open:
                ticker, side, signal_id = position["ticker"], position["side"], position["id"]
                key = (ticker, side)
                dedup = f"TB|{scanner.BOOK}|{signal_id}"
                self.open.setdefault(key, {})[(scanner.BOOK, signal_id)] = dedup in delivered

    def on_event(self, book, kind, d):
        key = (d["ticker"], d["side"])
        if kind == "BUY":
            if self.open.get(key) or self.count.get(d["ticker"], 0) >= self.per_market:
                return False
            ok = self.queue(d["ts"], notify.TESTING_BUY, f"TB|{book}|{d['id']}",
                            notify.testing_buy(d["side"], d["ts"], d["ask"], d.get("target")), ticker=d["ticker"])
            if ok:
                self.open.setdefault(key, {})[(book, d["id"])] = True
                self.count[d["ticker"]] = self.count.get(d["ticker"], 0) + 1
            return ok
        token = (book, d["id"])
        if kind == "SELL" and token in self.open.get(key, {}):
            relayed = self.open[key].pop(token)
            if not self.open[key]:
                del self.open[key]
            if relayed and self.outbox is not None:
                dedup = f"TB|{book}|{d['id']}"
                row = self.outbox.db.execute(
                    "SELECT 1 FROM notices WHERE kind=? AND dedup_key=? AND status='SENT'",
                    (notify.TESTING_BUY, dedup),
                ).fetchone()
                relayed = row is not None
            if not relayed:
                return False
            reason = d.get("reason") or "5-MIN WINDOW ENDED"
            return self.queue(d["ts"], notify.TESTING_SELL, f"TS|{book}|{d['id']}",
                              notify.testing_sell(d["side"], d["ts"], d.get("bid"), reason), ticker=d["ticker"])
        return False
