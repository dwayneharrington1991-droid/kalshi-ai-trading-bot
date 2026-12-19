"""Verify executed-trade fields: capture raw trade messages (read-only subscribe, one market, short window) and match
each by trade_id against the public REST trade history. Compares yes/no price, count, taker side (and the two
taker-book fields) and timestamp (ts_ms vs created_time). Raw messages go to a scratch file under ~/.kalshi-research
(not the recorder's output). No key material is printed or written.
"""
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_trade_probe as TP  # noqa: E402
import research_road90_ws_recorder as R  # noqa: E402

SCRATCH = Path.home() / ".kalshi-research" / "trade_capture_verify.jsonl"
SUMMARY = Path.home() / ".kalshi-research" / "trade_verify.json"


async def capture(ticker: str, window_s: int):
    import websockets
    key, kind = R.load_key(R.KEY_FILE)
    headers = R.auth_headers(key, kind, R.read_key_id())
    msgs = []
    async with websockets.connect(R.WS_URL, additional_headers=headers, open_timeout=20) as ws:
        await ws.send(json.dumps({"id": 1, "cmd": "subscribe",
                                  "params": {"channels": ["trade"], "market_tickers": [ticker]}}))
        end = time.time() + window_s
        while time.time() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, end - time.time()))
            except asyncio.TimeoutError:
                break
            m = json.loads(raw)
            if m.get("type") == "trade":
                msgs.append({"received_at": time.time(), "msg": m.get("msg") or {}})
    with open(SCRATCH, "w", encoding="utf-8") as fh:
        for r in msgs:
            fh.write(json.dumps(r) + "\n")
    return msgs


def public_index(ticker: str, since: float, until: float):
    import urllib.parse, urllib.request
    idx, cursor = {}, None
    for _ in range(50):
        q = {"ticker": ticker, "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        body = json.load(urllib.request.urlopen(urllib.request.Request(
            f"{TP.PUBLIC}/markets/trades?{urllib.parse.urlencode(q)}", headers={"User-Agent": "research-client"}),
            timeout=20))
        trades = body.get("trades", [])
        for t in trades:
            idx[t["trade_id"]] = t
        cursor = body.get("cursor")
        if not cursor or not trades:
            break
        oldest = datetime.fromisoformat(trades[-1]["created_time"].replace("Z", "+00:00")).timestamp()
        if oldest < since - 60:
            break
    return idx


def compare(msgs, pub):
    res = {"captured": len(msgs), "matched": 0, "not_in_public_yet": 0, "mismatch": {}, "examples": []}
    fields = ("yes_price_dollars", "no_price_dollars", "count_fp", "taker_side", "taker_outcome_side",
              "taker_book_side", "is_block_trade")
    for r in msgs:
        m = r["msg"]
        p = pub.get(m.get("trade_id"))
        if p is None:
            res["not_in_public_yet"] += 1
            continue
        res["matched"] += 1
        for f in fields:
            a, b = m.get(f), p.get(f)
            if isinstance(a, float) or isinstance(b, float):
                same = a is not None and b is not None and abs(float(a) - float(b)) < 1e-9
            else:
                same = str(a) == str(b)
            if not same:
                res["mismatch"][f] = res["mismatch"].get(f, 0) + 1
                if len(res["examples"]) < 3:
                    res["examples"].append({"field": f, "ws": a, "public": b})
        ts_pub = datetime.fromisoformat(p["created_time"].replace("Z", "+00:00")).timestamp()
        ts_ws = m.get("ts_ms", 0) / 1000.0
        d = abs(ts_ws - ts_pub)
        res.setdefault("timestamp_abs_diff_s", []).append(round(d, 3))
    if res.get("timestamp_abs_diff_s"):
        v = sorted(res["timestamp_abs_diff_s"])
        res["timestamp_diff_s"] = {"median": v[len(v) // 2], "max": v[-1]}
    res.pop("timestamp_abs_diff_s", None)
    return res


if __name__ == "__main__":
    ticker, window = sys.argv[1], int(sys.argv[2])
    start = time.time()
    msgs = asyncio.run(capture(ticker, window))
    end = time.time()
    time.sleep(5)  # let public history catch up to the window
    pub = public_index(ticker, start, end + 5)
    out = compare(msgs, pub)
    out.update({"ticker": ticker, "window_s": window, "public_index_size": len(pub)})
    SUMMARY.write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print(json.dumps(out, indent=1, sort_keys=True))
