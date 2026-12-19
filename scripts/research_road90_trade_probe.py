"""Trade-subscription diagnostic (READ-ONLY, short, separate from the recorder's output).

Connects with the research key (via the recorder's own signing code), sends ONE subscribe for the trade channel on ONE
market, listens for at most WINDOW_S seconds, and sends nothing else. Records: the subscribe acknowledgement (or error),
every message type seen, and each trade message's count and fields (no key material is printed or written).
Public REST trade history for the same market and window is fetched (no key) to compare known activity.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ws_recorder as R  # noqa: E402
import urllib.parse, urllib.request  # noqa: E402

WINDOW_S = 180
PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"
OUT = Path.home() / ".kalshi-research" / "trade_probe.json"


async def probe(ticker: str):
    import websockets
    key, kind = R.load_key(R.KEY_FILE)
    key_id = R.read_key_id()
    headers = R.auth_headers(key, kind, key_id)
    rec = {"ticker": ticker, "started_at": time.time(), "window_s": WINDOW_S, "messages": {}, "subscribe_reply": None,
           "trade_messages": 0, "trade_fields": None, "errors": []}
    async with websockets.connect(R.WS_URL, additional_headers=headers, open_timeout=20) as ws:
        await ws.send(json.dumps({"id": 1, "cmd": "subscribe",
                                  "params": {"channels": ["trade"], "market_tickers": [ticker]}}))
        end = time.time() + WINDOW_S
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            m = json.loads(raw)
            typ = m.get("type", "?")
            rec["messages"][typ] = rec["messages"].get(typ, 0) + 1
            if m.get("id") == 1 and rec["subscribe_reply"] is None:
                rec["subscribe_reply"] = {"type": typ, "detail": m.get("msg")}
            if typ == "error":
                rec["errors"].append(str(m.get("msg", ""))[:200])
            if typ == "trade":
                body = m.get("msg") or {}
                rec["trade_messages"] += 1
                mk = body.get("market_ticker", "?")
                rec.setdefault("trade_by_market", {})
                rec["trade_by_market"][mk] = rec["trade_by_market"].get(mk, 0) + 1
                if rec["trade_fields"] is None:
                    rec["trade_fields"] = sorted(body.keys())
    rec["ended_at"] = time.time()
    return rec


def public_trades(ticker: str, since: float, until: float):
    """Count public trades in [since, until], paging by cursor until results are older than `since`."""
    from datetime import datetime
    def ts(t):
        return datetime.fromisoformat(t["created_time"].replace("Z", "+00:00")).timestamp()
    count, cursor = 0, None
    for _ in range(200):
        q = {"ticker": ticker, "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        req = urllib.request.Request(f"{PUBLIC}/markets/trades?{urllib.parse.urlencode(q)}",
                                     headers={"User-Agent": "research-client"})
        body = json.load(urllib.request.urlopen(req, timeout=20))
        trades = body.get("trades", [])
        count += sum(1 for t in trades if since <= ts(t) <= until)
        oldest = min((ts(t) for t in trades), default=0)
        cursor = body.get("cursor")
        if not cursor or not trades or oldest < since:
            break
    return count


if __name__ == "__main__":
    ticker = sys.argv[1]
    result = asyncio.run(probe(ticker))
    result["public_trades_in_window"] = public_trades(ticker, result["started_at"], result["ended_at"])
    OUT.write_text(json.dumps(result, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("subscribe_reply", "messages", "trade_messages", "trade_by_market",
                                             "trade_fields", "errors", "public_trades_in_window")},
                     indent=1, sort_keys=True))
