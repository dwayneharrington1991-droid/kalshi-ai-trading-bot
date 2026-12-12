"""Isolated desktop research recorder for Kalshi market-data WebSocket (read-only).

Separate from production: never imports or modifies the production client. It
signs the WebSocket handshake with a research key, which may be Ed25519 (Kalshi's
recommended type) or RSA-PSS, and records raw market-data messages with receipt
timestamps and per-market sequence checks.

Read-only by construction: the only outbound command is ``subscribe`` to market-data
channels. No order, cancel, amend or portfolio command exists in this file.

Secrets: the key ID is read from the environment variable KALSHI_RESEARCH_API_KEY or
from the restricted file ~/.kalshi-research/key_id.txt. Values are never printed.
"""
from __future__ import annotations

import argparse
import base64
import asyncio
import gzip
import json
import os
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
from cryptography.hazmat.primitives.serialization import load_pem_private_key

WS_PATH = "/trade-api/ws/v2"
WS_URL = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
KEY_DIR = Path(os.path.expanduser("~")) / ".kalshi-research"
KEY_FILE = KEY_DIR / "kalshi_research_private_key.pem"
# Read-only market-data channels only.
CHANNELS = ["orderbook_delta", "ticker"]


def load_key(path: Path):
    """Return (key_object, kind). Raises ValueError for unusable keys; never includes key bytes in errors."""
    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except Exception as exc:  # noqa: BLE001 - message must not echo file content
        raise ValueError(f"private key failed to parse ({type(exc).__name__})") from None
    if isinstance(key, ed25519.Ed25519PrivateKey):
        return key, "ed25519"
    if isinstance(key, rsa.RSAPrivateKey):
        return key, "rsa-pss"
    raise ValueError(f"unsupported key type: {type(key).__name__}")


def sign(key, kind: str, timestamp_ms: str, method: str, path: str) -> str:
    """Kalshi pre-sign text is timestamp + METHOD + path (no query string), base64 signature."""
    message = (timestamp_ms + method.upper() + path).encode("utf-8")
    if kind == "ed25519":
        signature = key.sign(message)  # RFC 8032, signs the message directly
    else:
        signature = key.sign(
            message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
    return base64.b64encode(signature).decode("ascii")


def auth_headers(key, kind: str, key_id: str) -> dict:
    ts = str(int(time.time() * 1000))
    return {
        "KALSHI-ACCESS-KEY": key_id,
        "KALSHI-ACCESS-TIMESTAMP": ts,
        "KALSHI-ACCESS-SIGNATURE": sign(key, kind, ts, "GET", WS_PATH),
    }


def read_key_id() -> str:
    value = os.environ.get("KALSHI_RESEARCH_API_KEY", "").strip()
    if not value:
        f = KEY_DIR / "key_id.txt"
        if f.exists():
            value = f.read_text(encoding="utf-8").strip()
    if not value:
        raise SystemExit("No research key ID configured (set KALSHI_RESEARCH_API_KEY or key_id.txt).")
    return value


class SequenceTracker:
    """Flags gaps and resets per (channel, sid). A gap means a dropped message; it is recorded, never filled."""

    def __init__(self):
        self.last: dict = {}
        self.gaps = 0

    def check(self, channel: str, sid, seq) -> str:
        if seq is None:
            return "no-seq"
        key = (channel, sid)
        prev = self.last.get(key)
        self.last[key] = seq
        if prev is None or seq == prev + 1:
            return "ok"
        if seq <= prev:
            return "reset-or-duplicate"
        self.gaps += 1
        return f"gap:{seq - prev - 1}"


def self_test() -> None:
    """Offline check: sign with a throwaway key of each type and verify with the public key.
    Uses no network and no research credentials."""
    from cryptography.exceptions import InvalidSignature

    ed = ed25519.Ed25519PrivateKey.generate()
    rs = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    msg = ("1703123456789" + "GET" + WS_PATH).encode()
    for key, kind in ((ed, "ed25519"), (rs, "rsa-pss")):
        sig = base64.b64decode(sign(key, kind, "1703123456789", "GET", WS_PATH))
        pub = key.public_key()
        try:
            if kind == "ed25519":
                pub.verify(sig, msg)
            else:
                pub.verify(sig, msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                                 salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
            print(f"self-test {kind}: signature verifies")
        except InvalidSignature:
            raise SystemExit(f"self-test {kind}: FAILED")
    t = SequenceTracker()
    assert t.check("orderbook_delta", 1, 1) == "ok"
    assert t.check("orderbook_delta", 1, 3) == "gap:1"
    assert t.check("orderbook_delta", 1, 2) == "reset-or-duplicate"
    print("self-test sequence tracker: ok")


async def record(out_dir: Path, tickers: list, seconds: int) -> None:
    import websockets  # local import: only needed for live recording

    key, kind = load_key(KEY_FILE)
    key_id = read_key_id()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = gzip.open(out_dir / f"ws_{int(time.time())}.jsonl.gz", "wt", encoding="utf-8")
    tracker = SequenceTracker()
    headers = auth_headers(key, kind, key_id)
    async with websockets.connect(WS_URL, additional_headers=headers) as ws:
        await ws.send(json.dumps({"id": 1, "cmd": "subscribe",
                                  "params": {"channels": CHANNELS, "market_tickers": tickers}}))
        deadline = time.time() + seconds
        while time.time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(1, deadline - time.time()))
            received = time.time()
            msg = json.loads(raw)
            body = msg.get("msg", {})
            seq = msg.get("seq")
            status = tracker.check(msg.get("type", ""), msg.get("sid"), seq)
            out.write(json.dumps({"received_at": received, "type": msg.get("type"), "seq": seq,
                                  "seq_status": status, "msg": body}) + "\n")
    out.close()
    print(json.dumps({"seconds": seconds, "sequence_gaps": tracker.gaps, "key_type": kind}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--tickers", nargs="*", default=[])
    ap.add_argument("--seconds", type=int, default=300)
    ap.add_argument("--out", type=Path, default=Path("research_recorder"))
    a = ap.parse_args()
    if a.self_test:
        self_test()
    if a.record:
        if not a.tickers:
            raise SystemExit("Give explicit --tickers; the recorder does not auto-discover markets.")
        asyncio.run(record(a.out, a.tickers, a.seconds))


if __name__ == "__main__":
    main()
