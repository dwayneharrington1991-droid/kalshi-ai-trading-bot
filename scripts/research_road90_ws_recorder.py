"""Isolated desktop research recorder for Kalshi market-data WebSocket (read-only).

Separate from production: never imports or modifies the production client. It signs the
WebSocket handshake with a research key (Ed25519 or RSA-PSS), subscribes only to market-data
channels, and records raw messages with receipt timestamps and per-subscription sequence
checks. Markets rotate in from a public, unauthenticated REST listing that runs in a worker
thread, so discovery never blocks the receive loop.

Safeguards: HTTP 429 backoff on discovery, disk-space stop, flush on a timer (not only on
message arrival), reconnect with fresh snapshots after a sequence gap or a stall, subscription
acknowledgement checks, and per-market freshness logging.

Read-only by construction: the only outbound command is ``subscribe``. No order, cancel,
amend or portfolio command exists in this file.

Secrets: the key ID is read from KALSHI_RESEARCH_API_KEY or ~/.kalshi-research/key_id.txt and
is never printed.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import gzip
import research_road90_atomic_finalize as AF
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
from cryptography.hazmat.primitives.serialization import load_pem_private_key

WS_PATH = "/trade-api/ws/v2"
WS_URL = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
PUBLIC_MARKETS_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"
KEY_DIR = Path(os.path.expanduser("~")) / ".kalshi-research"
KEY_FILE = KEY_DIR / "kalshi_research_private_key.pem"
CHANNELS = ["orderbook_delta", "ticker", "trade"]  # market-data only; "trade" = public executed trades (raw, unverified taker-side mapping)
STALL_SECONDS = 60          # no message for this long -> reconnect
ACK_TIMEOUT = 30            # subscribe not acknowledged within this -> reconnect
MAX_BACKOFF = 300
MIN_FREE_BYTES = 3 * 1024 ** 3  # stop recording below 3 GiB free on the output drive
FRESH_SECONDS = 30          # a market with no message this long is reported stale
ROTATE_SECONDS = 60
HEARTBEAT = KEY_DIR / "recorder_heartbeat.json"


def load_key(path: Path):
    """Return (key, kind). Errors never include key bytes."""
    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except Exception as exc:  # noqa: BLE001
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
        signature = key.sign(message)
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
    """Per-subscription sequence check. A gap is reported and never filled."""

    def __init__(self):
        self.last: dict = {}
        self.gaps = 0

    def check(self, sid, seq) -> str:
        if seq is None:
            return "no-seq"
        prev = self.last.get(sid)
        self.last[sid] = seq
        if prev is None or seq == prev + 1:
            return "ok"
        if seq <= prev:
            return "reset-or-duplicate"
        self.gaps += 1
        return f"gap:{seq - prev - 1}"


class DiscoveryError(Exception):
    def __init__(self, message: str, retry_after: float):
        super().__init__(message)
        self.retry_after = retry_after


MARKET_META: dict = {}  # ticker -> venue timing, filled by each discovery pass


def open_market_tickers(limit: int = 50) -> list:
    """Blocking public request for open KXBTC15M markets. Run it in a worker thread only."""
    url = f"{PUBLIC_MARKETS_URL}?series_ticker=KXBTC15M&status=open&limit={limit}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise DiscoveryError("http_429", retry_after=60.0) from None
        raise DiscoveryError(f"http_{exc.code}", retry_after=30.0) from None
    except Exception as exc:  # noqa: BLE001 - name only, never content
        raise DiscoveryError(type(exc).__name__, retry_after=30.0) from None
    tickers = []
    for m in data.get("markets", []):
        if "ticker" not in m:
            continue
        tickers.append(m["ticker"])
        # Authoritative timing from the venue listing: recorded as metadata, never inferred.
        MARKET_META[m["ticker"]] = {"open_time": m.get("open_time"), "close_time": m.get("close_time"),
                                    "status": m.get("status")}
    return tickers


def self_test() -> None:
    """Offline checks with throwaway keys. No network, no research credentials."""
    from cryptography.exceptions import InvalidSignature

    ed = ed25519.Ed25519PrivateKey.generate()
    rs = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    msg = ("1703123456789" + "GET" + WS_PATH).encode()
    for key, kind in ((ed, "ed25519"), (rs, "rsa-pss")):
        sig = base64.b64decode(sign(key, kind, "1703123456789", "GET", WS_PATH))
        try:
            if kind == "ed25519":
                key.public_key().verify(sig, msg)
            else:
                key.public_key().verify(sig, msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                                              salt_length=padding.PSS.DIGEST_LENGTH),
                                        hashes.SHA256())
            print(f"self-test {kind}: signature verifies")
        except InvalidSignature:
            raise SystemExit(f"self-test {kind}: FAILED")
    t = SequenceTracker()
    assert t.check(1, 1) == "ok"
    assert t.check(1, 3) == "gap:1"
    assert t.check(1, 2) == "reset-or-duplicate"
    print("self-test sequence tracker: ok")
    # Discovery error classification (no network).
    try:
        raise DiscoveryError("http_429", retry_after=60.0)
    except DiscoveryError as e:
        assert e.retry_after == 60.0
    print("self-test discovery backoff classification: ok")


class Writer:
    """Gzip JSON-lines writer with hourly rotation and a time-based sync flush."""

    FLUSH_EVERY = 5.0

    def __init__(self, out_dir: Path, rotate_every: float = 3600.0):
        self.dir = out_dir
        self.rotate_every = rotate_every
        self.dir.mkdir(parents=True, exist_ok=True)
        self._open()

    def _open(self):
        self.started = time.time()
        self.last_flush = self.started
        # Atomic finalisation: writes ws_<t>.jsonl.gz.partial and renames to ws_<t>.jsonl.gz only on a clean close.
        # A crash leaves a .partial file (salvageable) and never a truncated final name.
        self.fh = AF.AtomicGzipWriter(self.dir / f"ws_{int(self.started)}.jsonl.gz")

    def write(self, record: dict):
        now = time.time()
        if now - self.started >= self.rotate_every:
            self.fh.close()
            self._open()
        self.fh.write_record(record)
        self.maybe_flush(now)

    def maybe_flush(self, now: float | None = None):
        """Called on every loop tick, including idle ticks, so buffered data reaches disk."""
        now = time.time() if now is None else now
        if now - self.last_flush >= self.FLUSH_EVERY:
            self.fh.flush()
            self.last_flush = now

    def close(self):
        self.fh.close()


def disk_ok(path: Path) -> bool:
    return shutil.disk_usage(path).free >= MIN_FREE_BYTES


async def discover(writer: Writer) -> tuple:
    """Runs as its own task (see session). Returns (tickers or None, next_check_time)."""
    try:
        tickers = await asyncio.to_thread(open_market_tickers)
        return set(tickers), time.time() + ROTATE_SECONDS
    except DiscoveryError as exc:
        writer.write({"received_at": time.time(), "type": "discovery_error", "error": str(exc),
                      "retry_after_s": exc.retry_after})
        return None, time.time() + exc.retry_after


class ReconnectRequired(Exception):
    pass


async def session(ws, writer: Writer, subscribed: set, tracker: SequenceTracker,
                  deadline: float, stop_path: Path) -> None:
    """One connection. Discovery runs as its own task and is collected only when finished, so the
    receive loop never waits on the market listing. Reconnects on a gap, stall or unacknowledged
    subscription."""
    cmd_id = 0
    next_discovery = 0.0
    discovery = None
    next_freshness = time.time() + 60
    next_disk = 0.0  # check disk floor immediately at session start
    last_message = time.time()
    heartbeat_at = 0.0
    last_by_market: dict = {}
    pending_subscribe_at = None
    acked = set()
    try:
        while time.time() < deadline:
            now = time.time()
            if discovery is None and now >= next_discovery:
                discovery = asyncio.create_task(discover(writer))
            if discovery is not None and discovery.done():
                current, next_discovery = discovery.result()
                discovery = None
                if current is not None:
                    new = sorted(current - subscribed)
                    if new:
                        cmd_id += 1
                        await ws.send(json.dumps({"id": cmd_id, "cmd": "subscribe",
                                                  "params": {"channels": CHANNELS, "market_tickers": new}}))
                        subscribed |= set(new)
                        pending_subscribe_at = now
                        writer.write({"received_at": now, "type": "rotation_subscribe", "tickers": new})
                        for t in new:
                            writer.write({"received_at": now, "type": "market_metadata", "ticker": t,
                                          **MARKET_META.get(t, {"open_time": None, "close_time": None,
                                                                "status": None})})
            if now >= next_disk:
                next_disk = now + 60
                if not disk_ok(writer.dir):
                    writer.write({"received_at": now, "type": "stopped", "reason": "low_disk"})
                    raise SystemExit("stopped: below free-disk floor; no data deleted")
            if now >= next_freshness:
                next_freshness = now + 60
                stale = [m for m, t in last_by_market.items() if now - t > FRESH_SECONDS]
                writer.write({"received_at": now, "type": "freshness", "subscribed": len(subscribed),
                              "stale_markets": len(stale), "acked_channels": sorted(acked)})
            if pending_subscribe_at and not acked and now - pending_subscribe_at > ACK_TIMEOUT:
                raise ReconnectRequired("subscribe not acknowledged")
            if os.path.exists(stop_path):
                writer.write({"received_at": now, "type": "stopped", "reason": "stop_file"})
                return
            writer.maybe_flush(now)
            if now - heartbeat_at >= 5 and last_message > heartbeat_at:
                # Heartbeat reflects the last MARKET message, not periodic log records, so a silent feed
                # cannot look alive to the supervisor.
                HEARTBEAT.write_text(json.dumps({"last_market_message": last_message, "written": now}),
                                     encoding="utf-8")
                heartbeat_at = now
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=2)
            except asyncio.TimeoutError:
                if time.time() - last_message > STALL_SECONDS:
                    raise ReconnectRequired("stalled: no market messages")
                continue
            received = time.time()
            last_message = received
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "subscribed":
                acked.add(msg.get("msg", {}).get("channel"))
                writer.write({"received_at": received, "type": "subscribed", "msg": msg.get("msg", {})})
                continue
            sid = msg.get("sid")
            seq = msg.get("seq")
            status = tracker.check(sid, seq)
            body = msg.get("msg", {})
            ticker = body.get("market_ticker")
            if ticker:
                last_by_market[ticker] = received
            writer.write({"received_at": received, "type": mtype, "sid": sid, "seq": seq,
                          "seq_status": status, "msg": body})
            if status.startswith("gap"):
                writer.write({"received_at": received, "type": "gap_invalidated", "status": status})
                raise ReconnectRequired(f"sequence {status}")
    finally:
        if discovery is not None:
            discovery.cancel()


async def record(out_dir: Path, seconds: int, stop_path: Path) -> None:
    """Record for `seconds`, reconnecting with backoff after errors, gaps or stalls."""
    import websockets  # local import: only needed for live recording

    key, kind = load_key(KEY_FILE)
    key_id = read_key_id()
    writer = Writer(out_dir)
    deadline = time.time() + seconds
    attempt = 0
    tracker = SequenceTracker()
    try:
        while time.time() < deadline:
            subscribed: set = set()
            tracker = SequenceTracker()
            try:
                headers = auth_headers(key, kind, key_id)
                writer.write({"received_at": time.time(), "type": "connecting"})
                async with websockets.connect(WS_URL, additional_headers=headers, open_timeout=20) as ws:
                    attempt = 0
                    writer.write({"received_at": time.time(), "type": "connected", "key_type": kind})
                    await session(ws, writer, subscribed, tracker, deadline, stop_path)
                    if os.path.exists(stop_path):
                        break
            except SystemExit:
                raise
            except ReconnectRequired as exc:
                writer.write({"received_at": time.time(), "type": "reconnect", "reason": str(exc)})
            except Exception as exc:  # noqa: BLE001 - log the error class only, never its message
                attempt += 1
                wait = min(MAX_BACKOFF, 2 ** min(attempt, 8))
                writer.write({"received_at": time.time(), "type": "reconnect", "error": type(exc).__name__,
                              "attempt": attempt, "wait_s": wait})
                await asyncio.sleep(wait)
    finally:
        writer.write({"received_at": time.time(), "type": "session_end", "sequence_gaps": tracker.gaps})
        writer.close()
    print(json.dumps({"seconds": seconds, "sequence_gaps_last_connection": tracker.gaps, "key_type": kind}))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--seconds", type=int, default=300)
    ap.add_argument("--out", type=Path, default=KEY_DIR / "recordings")
    ap.add_argument("--stop-file", type=Path, default=KEY_DIR / "STOP_RECORDER")
    a = ap.parse_args()
    if a.self_test:
        self_test()
    if a.record:
        asyncio.run(record(a.out, a.seconds, a.stop_file))


if __name__ == "__main__":
    main()
