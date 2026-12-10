"""BUY / SELL relay (owner's three-line format; experimental research stream with a pinned disclosure).

Rules:
  * a BUY is sent ONLY with a model-produced executable SELL target; without a credible target nothing is sent;
  * duplicate protection: at most one open notified position per contract side (no arbitrary per-market cap);
  * a SELL is sent only for a BUY that was actually delivered (SENT), at the executable exit bid, with the reason
    TARGET REACHED, FORECAST DETERIORATED or WINDOW ENDED;
  * scanning continues for the whole market on both sides; after a SELL the side is free for the next opportunity.
"""
import scalp_notify as notify

PER_MARKET = None


class TestingRelay:
    def __init__(self, queue, per_market=PER_MARKET, delivered=None, target=None):
        # delivered(dedup_key) -> True only if that notice actually reached Telegram (SENT); a SELL is never sent
        # for a BUY the owner did not receive (disabled, expired, rate-limited or still queued)
        self.queue, self.per_market, self.delivered = queue, per_market, delivered
        self.target = target       # target(details) -> executable bid target or None (no credible target -> no BUY)
        self.open = {}            # (ticker, side) -> (book, signal id)
        self.count = {}           # ticker -> BUY notices relayed

    def hook(self, book):
        return lambda kind, d: self.on_event(book, kind, d)

    def on_event(self, book, kind, d):
        key = (d["ticker"], d["side"])
        if kind == "BUY":
            if key in self.open or (self.per_market is not None and self.count.get(d["ticker"], 0) >= self.per_market):
                return False
            tgt = d.get("target")
            if tgt is None and self.target is not None:
                try:
                    tgt = self.target(d)
                except Exception:  # noqa: BLE001 - no credible target -> no BUY
                    tgt = None
            text = notify.pred_buy(d["side"], d["ts"], d["ask"], tgt)
            if text is None:
                return False
            ok = self.queue(d["ts"], notify.PRED_BUY, f"TB|{book}|{d['id']}", text, ticker=d["ticker"])
            if ok:
                self.open[key] = (book, d["id"])
                self.count[d["ticker"]] = self.count.get(d["ticker"], 0) + 1
            return ok
        if kind == "SELL" and self.open.get(key) == (book, d["id"]):
            del self.open[key]
            if self.delivered is not None and not self.delivered(f"TB|{book}|{d['id']}"):
                return False
            reason = d.get("reason") or "WINDOW ENDED"
            return self.queue(d["ts"], notify.PRED_SELL, f"TS|{book}|{d['id']}",
                              notify.pred_sell(d["side"], d["ts"], d.get("bid"), reason), ticker=d["ticker"])
        return False
