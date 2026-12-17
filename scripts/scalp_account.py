"""READ-ONLY Kalshi account sync for Smart Scalp (systemd unit kalshi-scalp-account).

Purpose: notice the owner's OWN manual Kalshi BTC 15-minute fills automatically, rebuild the real position from the
authenticated fill records, and publish it to the Smart Scalp page and the scalp Telegram outbox.

NO-WRITE POLICY (enforced in code and tested):
* The single network path is ``ReadOnlyTransport.get``. Its HTTP method is a constant ("GET"); there is no parameter
  that could change it. ``guard()`` refuses every other method and every path outside a four-entry allowlist
  (fills, positions, settlements, api_keys) BEFORE any connection is opened.
* This module contains no order, cancel, amend or transfer endpoint and no code that builds a request body.
* Before ANY portfolio read, ``GET /api_keys`` must report that THIS key holds only read scopes. A key with any
  write scope is refused outright (never "used carefully"); no portfolio data is read with it.
* The private key is read from a 0600 file on the server only; the key id, signature and key file contents are
  never logged, written to the state file, sent to the page or sent to Telegram.

Source of truth: authenticated fill records (deduplicated by fill_id), cross-checked against the authenticated
position (position_fp) and settlements. Nothing is inferred from an order, a signal, a paper fill or a message.
Direction uses the canonical fill fields (outcome_side / book_side); YES exposure = UP, NO exposure = DOWN.
Detection is REST polling (fills every ~1 s, positions every 5 s, settlements every 30 s): about 10-15% of the Basic
read budget. The authenticated `fill` WebSocket is not used yet (see docs/smart-scalp-account-sync.md).
"""
import argparse
import base64
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode

from scalp_alert_preview import contract_percent

HOME = Path(os.environ.get("SCALP_HOME", str(Path.home() / "dual-ai-alerts" / "scalp")))
ENV_FILE = Path(os.path.expanduser(os.environ.get("KALSHI_READONLY_ENV", "~/.config/kalshi-scalp-readonly.env")))
API_HOST = "api.elections.kalshi.com"
SERIES_PREFIX = "KXBTC15M-"          # Bitcoin 15-minute markets only; every other fill is ignored
READ_METHOD = "GET"
ALLOWED_GET = {
    "/trade-api/v2/portfolio/fills": {"min_ts", "max_ts", "limit", "cursor", "subaccount"},
    "/trade-api/v2/portfolio/positions": {"limit", "cursor", "settlement_status", "subaccount", "count_filter"},
    "/trade-api/v2/portfolio/settlements": {"limit", "cursor", "min_ts", "subaccount"},
    "/trade-api/v2/api_keys": set(),
}
READ_ONLY_SCOPES = {"read", "read::portfolio_balance", "read::block_trade_accept"}
FILL_POLL_S, POSITIONS_POLL_S, SETTLEMENTS_POLL_S, SCOPE_CHECK_S = 1.0, 5.0, 30.0, 600.0
STALE_S = 10.0                       # account data older than this is shown as STALE
ORDER_SETTLE_S = 1.5          # hold a fill notice until its order's latest EXECUTION is at least this old
NOTIFY_MAX_FILL_AGE_S = 300.0        # a fill first seen later than this after it happened is recorded, not alerted
HISTORY_S = 86400.0                  # first start: fills of the last 24 h rebuild any open position
D0 = Decimal(0)


class WriteBlocked(Exception):
    """Raised for any attempt to use a method other than GET or a path outside the read allowlist."""


class AccountError(Exception):
    """Redacted, static diagnostics only (never response bodies, headers or credentials)."""


class RateLimited(AccountError):
    pass


def guard(method, path, params=None):
    """The no-write policy. Every request passes here before a connection exists."""
    if method != READ_METHOD:
        raise WriteBlocked("read-only account monitor: only GET is permitted")
    if path not in ALLOWED_GET:
        raise WriteBlocked("read-only account monitor: endpoint not on the read allowlist")
    extra = set(params or {}) - ALLOWED_GET[path]
    if extra:
        raise WriteBlocked("read-only account monitor: query parameter not allowed")
    for v in (params or {}).values():
        if not isinstance(v, (str, int)) or isinstance(v, bool):
            raise WriteBlocked("read-only account monitor: unsupported parameter value")


def _https_get(host, url, headers, timeout=4):
    conn = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        conn.request(READ_METHOD, url, headers=headers)
        r = conn.getresponse()
        return r.status, r.read(2_000_000)
    finally:
        conn.close()


class ReadOnlyTransport:
    def __init__(self, key_id, signer, opener=_https_get, host=API_HOST):
        if host != API_HOST:
            raise AccountError("unexpected authenticated API host")
        self._key_id, self._signer, self._opener, self._host = key_id, signer, opener, host

    def request(self, method, path, params=None):
        guard(method, path, params)
        return self.get(path, params)

    def get(self, path, params=None):
        guard(READ_METHOD, path, params)
        stamp = str(int(time.time() * 1000))
        try:
            signature = self._signer(stamp + READ_METHOD + path)
        except Exception:
            raise AccountError("account signing unavailable") from None
        headers = {"KALSHI-ACCESS-KEY": self._key_id, "KALSHI-ACCESS-TIMESTAMP": stamp,
                   "KALSHI-ACCESS-SIGNATURE": signature,
                   "Accept": "application/json", "User-Agent": "btc-scalp-readonly-monitor"}
        url = path + ("?" + urlencode(params) if params else "")
        try:
            status, body = self._opener(self._host, url, headers)
        except (OSError, http.client.HTTPException) as exc:
            raise AccountError(f"network error ({type(exc).__name__}) on GET {path}") from None
        if status == 429:
            raise RateLimited(f"rate limited (429) on GET {path}")
        if status in (401, 403):
            raise AccountError(f"PERMISSION_DENIED (HTTP {status}) on GET {path}")
        if status != 200:
            raise AccountError(f"HTTP {status} on GET {path}")
        try:
            data = json.loads(body)
        except ValueError:
            raise AccountError(f"unreadable JSON on GET {path}") from None
        if not isinstance(data, dict):
            raise AccountError(f"unexpected response shape on GET {path}")
        return data

    def pages(self, path, key, params=None, max_pages=25):
        out, cursor, seen = [], None, set()
        for _ in range(max_pages):
            q = dict(params or {}, limit=200)
            if cursor:
                q["cursor"] = cursor
            page = self.get(path, q)
            if not isinstance(page.get(key), list):
                raise AccountError(f"schema: no '{key}' list on GET {path}")
            if any(not isinstance(row, dict) for row in page[key]):
                raise AccountError(f"malformed records on GET {path}")
            out.extend(page[key])
            if "cursor" not in page or (page["cursor"] is not None and not isinstance(page["cursor"], str)):
                raise AccountError(f"missing or invalid pagination cursor on GET {path}")
            cursor = page["cursor"]
            if not cursor:
                return out
            if cursor in seen:
                raise AccountError(f"repeated pagination cursor on GET {path}")
            seen.add(cursor)
        raise AccountError(f"pagination limit on GET {path}; reconciliation withheld")


# ---------------------------------------------------------------------------------------------- credentials
def read_env_file(path=ENV_FILE):
    """{KEY_ID, KEY_FILE} from a private (0600) env file, or None. Values are never printed."""
    try:
        if not path.is_file() or (os.name == "posix" and path.stat().st_mode & 0o077):
            return None
        vals = {}
        for line in path.read_text().splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k in ("KALSHI_READONLY_KEY_ID", "KALSHI_READONLY_KEY_FILE"):
                vals[k] = v.strip().strip('"').strip("'")
        if vals.get("KALSHI_READONLY_KEY_ID") and vals.get("KALSHI_READONLY_KEY_FILE"):
            return vals
    except OSError:
        pass
    return None


def load_signer(key_file):
    p = Path(os.path.expanduser(key_file))
    if not p.is_file():
        raise AccountError("private key file not found")
    if os.name == "posix" and p.stat().st_mode & 0o077:
        raise AccountError("private key file must be owner-only (chmod 600)")
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
        key = serialization.load_pem_private_key(p.read_bytes(), password=None)
    except Exception:  # noqa: BLE001 - never echo key material or parser detail
        raise AccountError("private key could not be loaded (PEM, unencrypted, RSA>=2048 or Ed25519)") from None
    if isinstance(key, Ed25519PrivateKey):
        return lambda msg: base64.b64encode(key.sign(msg.encode())).decode()
    if isinstance(key, RSAPrivateKey) and key.key_size >= 2048:
        return lambda msg: base64.b64encode(key.sign(
            msg.encode(), padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256())).decode()
    raise AccountError("unsupported key type (need RSA>=2048 or Ed25519)")


def verify_read_only(transport, key_id):
    """('READ_ONLY_VERIFIED', subaccount) or (refusal status, reason). Portfolio reads happen only after success."""
    data = transport.get("/trade-api/v2/api_keys")
    keys = data.get("api_keys")
    if not isinstance(keys, list):
        return "SCOPE_UNVERIFIED", "api_keys response has no list"
    matches = [k for k in keys if isinstance(k, dict) and key_id in (k.get("api_key_id"), k.get("id"))]
    if len(matches) != 1 or any(matches[0].get(field, key_id) != key_id for field in ("api_key_id", "id")):
        return "SCOPE_UNVERIFIED", "missing or ambiguous key metadata"
    me = matches[0]
    expiry = data.get("api_key_region_expiration_ts")
    if type(expiry) is int and expiry < time.time():
        return "SCOPE_UNVERIFIED", "expired location attestation"
    scopes = me.get("scopes")
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
        return "SCOPE_UNVERIFIED", "scopes missing or malformed"
    if any(s == "write" or s.startswith("write") for s in scopes):
        return "TRADING_CAPABLE_KEY_REFUSED", "key has a write scope; it is NOT used. Create a key with only 'read'."
    if "read" not in scopes or not set(scopes) <= READ_ONLY_SCOPES:
        return "SCOPE_UNVERIFIED", "key lacks the broad 'read' scope or has an unknown scope"
    if me.get("fcm_subtrader_id") is not None:
        return "SCOPE_UNVERIFIED", "FCM-bound key is not supported"
    sub = me.get("subaccount")
    if sub is not None and (type(sub) is not int or not 0 <= sub <= 63):
        return "SCOPE_UNVERIFIED", "invalid subaccount binding"
    return "READ_ONLY_VERIFIED", (sub or 0)


# ---------------------------------------------------------------------------------------------- fill records
def dec(v, what):
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise AccountError(f"bad {what}") from None
    if not d.is_finite() or not math.isfinite(float(d)):
        raise AccountError(f"bad {what}")
    return d


def parse_time(raw):
    if raw.get("created_time"):
        dt = datetime.fromisoformat(str(raw["created_time"]).replace("Z", "+00:00"))
        if dt.utcoffset() is None:
            raise AccountError("fill timestamp missing UTC offset")
        ts = dt.timestamp()
    elif raw.get("ts_ms") is not None:
        ts = float(raw["ts_ms"]) / 1000
    elif raw.get("ts") is not None:
        ts = float(raw["ts"])
    else:
        raise AccountError("fill has no execution time")
    if not math.isfinite(ts) or ts <= 0:
        raise AccountError("fill timestamp invalid")
    return ts


def normalize_fill(raw):
    """Canonical, exact (Decimal) fill. Raises AccountError for anything ambiguous: such a fill is quarantined and
    the position is shown UNRECONCILED rather than guessed."""
    fid = raw.get("fill_id") or raw.get("trade_id")
    ticker = raw.get("ticker") or raw.get("market_ticker")
    if not fid or not ticker:
        raise AccountError("fill id or ticker missing")
    # Live Kalshi fills, verified 2026-12-01 against Kalshi settlement records (yes_count_fp/no_count_fp and
    # yes/no_total_cost_dollars): outcome_side (= side) is the CONTRACT THE FILL ADDED, at that contract's price, and
    # book_side mirrors it (yes -> bid, no -> ask). `action` describes the order ("sell yes" here adds YES at the YES
    # price while closing NO) and does NOT change the direction. Kalshi nets YES against NO in position_fp.
    contract, book, legacy = raw.get("outcome_side"), raw.get("book_side"), raw.get("side")
    if contract is None:
        contract = legacy if legacy is not None else {"bid": "yes", "ask": "no"}.get(book)
    if contract not in ("yes", "no") or (book is not None and book != ("bid" if contract == "yes" else "ask")):
        raise AccountError("fill direction missing or conflicting")
    if legacy is not None and legacy != contract:
        raise AccountError("canonical and legacy fill contract disagree")
    outcome = contract
    count = dec(raw.get("count_fp", raw.get("count")), "count")
    if raw.get("yes_price_dollars") is not None:
        yes = dec(raw["yes_price_dollars"], "yes price")
    elif raw.get("no_price_dollars") is not None:
        yes = 1 - dec(raw["no_price_dollars"], "no price")
    else:
        raise AccountError("fill price missing")
    no = dec(raw["no_price_dollars"], "no price") if raw.get("no_price_dollars") is not None else 1 - yes
    if abs(yes + no - 1) > Decimal("0.000001"):
        raise AccountError("YES and NO fill prices do not sum to $1")
    fee_raw = raw.get("fee_cost")
    if not isinstance(fee_raw, str):                    # current schema: fixed-point DOLLAR string
        raise AccountError("fee units unverified (fee_cost is not a fixed-point dollar string)")
    fee = dec(fee_raw, "fee")
    if count <= 0 or not D0 <= yes <= 1 or fee < 0:
        raise AccountError("fill values out of range")
    return {"fill_id": str(fid), "ticker": str(ticker), "outcome": outcome, "count": count, "yes_price": yes,
            "no_price": no, "fee": fee, "exchange_ts": parse_time(raw), "order_id": str(raw.get("order_id") or "")}


def _side(outcome):
    return "UP" if outcome == "yes" else "DOWN"


def build_positions(fills, settlements=None):
    """Replay confirmed fills (sorted by execution time, then fill id; duplicates impossible: keyed by fill_id) into
    position cycles. Weighted-average cost; an opposite-side fill is a SELL of the held side at that side's price
    (selling YES at p == buying NO at 1-p). Realized net = qty * (sell - avg) - sell fees - entry fees of the sold
    contracts (pro rata). Settlement closes any remainder at $1/$0 from the authenticated market_result."""
    settlements = settlements or {}
    cycles, by_ticker = [], {}
    for f in sorted(fills, key=lambda f: (f["ticker"], f["exchange_ts"], f["fill_id"])):
        by_ticker.setdefault(f["ticker"], []).append(f)
    for ticker, fs in by_ticker.items():
        q, avg, open_fees, cyc = D0, D0, D0, None

        def open_cycle(f, side):
            c = {"cycle_id": f"{ticker}:{f['fill_id']}", "ticker": ticker, "side": side,
                 "opened_ts": f["exchange_ts"], "closed_ts": None, "status": "OPEN", "close_reason": None,
                 "bought": D0, "buy_cost": D0, "sold": D0, "sell_proceeds": D0, "fees": D0, "realized": D0,
                 "events": []}
            cycles.append(c)
            return c

        for f in fs:
            side = _side(f["outcome"])
            px = f["yes_price"] if f["outcome"] == "yes" else f["no_price"]
            delta = f["count"] if f["outcome"] == "yes" else -f["count"]
            remaining, fee_left = f["count"], f["fee"]
            if q != 0 and (q > 0) != (delta > 0):        # reduces the held side: a SELL
                held = abs(q)
                close = min(remaining, held)
                sell_px = 1 - px                          # price of the held side in this fill
                fee_close = (f["fee"] * close / f["count"]) if close != f["count"] else f["fee"]
                entry_part = open_fees * close / held
                realized = close * (sell_px - avg) - fee_close - entry_part
                open_fees -= entry_part
                q = q - close if q > 0 else q + close
                cyc["sold"] += close
                cyc["sell_proceeds"] += close * sell_px
                cyc["fees"] += fee_close
                cyc["realized"] += realized
                cyc["events"].append({"kind": "SELL" if q != 0 else "SELL_CLOSE", "fill_id": f["fill_id"],
                                      "order_id": f.get("order_id") or "",
                                      "qty": close, "price": sell_px, "fee": fee_close, "realized": realized,
                                      "qty_after": abs(q), "ts": f["exchange_ts"]})
                if q == 0:
                    cyc.update(status="CLOSED", closed_ts=f["exchange_ts"], close_reason="SOLD")
                    avg, open_fees, cyc = D0, D0, None
                remaining -= close
                fee_left = f["fee"] - fee_close
                if remaining <= 0:
                    continue
            # BUY (new cycle, add to the same side, or the remainder of a fill that flipped the position)
            first = q == 0
            if first:
                cyc = open_cycle(f, side)
            held = abs(q)
            avg = (avg * held + px * remaining) / (held + remaining)
            open_fees += fee_left
            q = q + remaining if delta > 0 else q - remaining
            cyc["bought"] += remaining
            cyc["buy_cost"] += remaining * px
            cyc["fees"] += fee_left
            cyc["events"].append({"kind": "BUY" if first else "BUY_ADD", "fill_id": f["fill_id"], "qty": remaining,
                                  "order_id": f.get("order_id") or "",
                                  "price": px, "fee": fee_left, "qty_after": abs(q), "avg_entry": avg, "ts": f["exchange_ts"]})
        if cyc is not None:
            cyc["qty"], cyc["avg_entry"], cyc["open_entry_fees"] = abs(q), avg, open_fees
            s = settlements.get(ticker)
            if s and s["market_result"] in ("yes", "no") and s["settled_ts"] >= cyc["events"][-1]["ts"]:
                payout = Decimal(1) if (s["market_result"] == "yes") == (cyc["side"] == "UP") else D0
                realized = abs(q) * (payout - avg) - open_fees
                cyc["realized"] += realized
                cyc["events"].append({"kind": "SETTLED", "fill_id": None, "qty": abs(q), "price": payout,
                                      "fee": D0, "realized": realized, "qty_after": D0, "ts": s["settled_ts"],
                                      "market_result": s["market_result"]})
                cyc.update(status="CLOSED", closed_ts=s["settled_ts"], close_reason="SETTLED", qty=D0,
                           open_entry_fees=D0)
    for c in cycles:
        c.setdefault("qty", D0)
        c.setdefault("avg_entry", (c["buy_cost"] / c["bought"]) if c["bought"] else D0)
        c.setdefault("open_entry_fees", D0)
        c["avg_buy_price"] = (c["buy_cost"] / c["bought"]) if c["bought"] else D0
    return cycles


def market_close_ts(ticker):
    """KXBTC15M-26NOV301530-30 closes at 15:30 US Eastern on 2026-11-30 (the ticker's own timestamp)."""
    try:
        from zoneinfo import ZoneInfo
        series, stamp, minute = ticker.split("-")
        if series != SERIES_PREFIX[:-1] or stamp[-2:] != minute or minute not in {"00", "15", "30", "45"}:
            return None
        dt = datetime.strptime(stamp, "%y%b%d%H%M").replace(tzinfo=ZoneInfo("America/New_York"))
        if dt.utcoffset() != dt.replace(fold=1).utcoffset():
            return None
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------------------------- store
SCHEMA = """CREATE TABLE IF NOT EXISTS fills(fill_id TEXT PRIMARY KEY, ticker TEXT NOT NULL, outcome TEXT NOT NULL,
  count TEXT NOT NULL, yes_price TEXT NOT NULL, no_price TEXT NOT NULL, fee TEXT NOT NULL, exchange_ts REAL NOT NULL,
  order_id TEXT, received_at REAL NOT NULL, source TEXT NOT NULL, raw TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settlements(ticker TEXT PRIMARY KEY, market_result TEXT, revenue_cents INTEGER,
  fee TEXT, settled_ts REAL, received_at REAL NOT NULL, raw TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quarantine(raw_sha TEXT PRIMARY KEY, reason TEXT, received_at REAL, raw TEXT);
CREATE TABLE IF NOT EXISTS quarantine_resolved(raw_sha TEXT PRIMARY KEY, resolved_at REAL NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS account_binding (id INTEGER PRIMARY KEY CHECK(id=1), binding TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, ts REAL NOT NULL,
  kind TEXT NOT NULL, ticker TEXT, cycle_id TEXT, fill_ts REAL, notified INTEGER NOT NULL, detail TEXT);"""


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path else HOME / "account.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=2.0, isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.resolve_direction_quarantine(time.time())

    # sales quarantined by the pre-2026-12-01 direction rule (sell fills read as disagreeing); the original rows stay
    RESOLVABLE = ("canonical and legacy fill direction disagree",)

    def resolve_direction_quarantine(self, now):
        """Re-check fills quarantined only by the old direction rule. Each one that now normalizes cleanly and is
        not a contradictory copy is added as a fill and marked resolved; the quarantine row itself is kept."""
        rows = self.db.execute(
            "SELECT raw_sha, raw FROM quarantine WHERE reason IN (%s) AND raw_sha NOT IN "
            "(SELECT raw_sha FROM quarantine_resolved)" % ",".join("?" * len(self.RESOLVABLE)),
            self.RESOLVABLE).fetchall()
        for sha, blob in rows:
            try:
                raw = json.loads(blob)
                normalize_fill(raw)
            except (AccountError, ValueError, TypeError):
                continue
            before = self.db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
            self.add_fill(raw, now, source="requeue")
            if self.db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == before:
                self.db.execute("INSERT OR IGNORE INTO quarantine_resolved VALUES(?,?,?)",
                                (sha, now, "re-read with the corrected buy/sell direction rule"))

    def bind(self, key_id, subaccount):
        binding = hashlib.sha256(f"{key_id}:{subaccount}".encode()).hexdigest()
        self.db.execute(
            "INSERT OR IGNORE INTO account_binding SELECT 1, ? "
            "WHERE NOT EXISTS(SELECT 1 FROM fills) AND NOT EXISTS(SELECT 1 FROM settlements) "
            "AND NOT EXISTS(SELECT 1 FROM events) AND NOT EXISTS(SELECT 1 FROM quarantine)", (binding,)
        )
        row = self.db.execute("SELECT binding FROM account_binding WHERE id=1").fetchone()
        return row is not None and row[0] == binding

    def add_fill(self, raw, now, source="rest"):
        """True if this fill_id is new. Ambiguous records are quarantined (never guessed)."""
        try:
            f = normalize_fill(raw)
            if f["exchange_ts"] > now + 5:
                raise AccountError("future-dated fill")
        except (AccountError, ValueError, TypeError) as exc:
            blob = json.dumps(raw, sort_keys=True, default=str)
            self.db.execute("INSERT OR IGNORE INTO quarantine VALUES(?,?,?,?)",
                            (hashlib.sha256(blob.encode()).hexdigest(), str(exc)[:120], now, blob))
            return False
        if not f["ticker"].startswith(SERIES_PREFIX):
            return False
        cur = self.db.execute(
            "INSERT OR IGNORE INTO fills VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (f["fill_id"], f["ticker"], f["outcome"], str(f["count"]), str(f["yes_price"]), str(f["no_price"]),
             str(f["fee"]), f["exchange_ts"], f["order_id"], now, source, json.dumps(raw, sort_keys=True)))
        if cur.rowcount == 1:
            return True
        old = self.db.execute("SELECT ticker, outcome, count, yes_price, fee, exchange_ts, order_id FROM fills WHERE fill_id=?",
                              (f["fill_id"],)).fetchone()
        if old is not None and ((old[0], old[1], Decimal(old[2]), Decimal(old[3]), Decimal(old[4])) != (
                f["ticker"], f["outcome"], f["count"], f["yes_price"], f["fee"]) or abs(old[5] - f["exchange_ts"]) > 0.001 or old[6] != f["order_id"]):
            blob = json.dumps(raw, sort_keys=True, default=str)
            self.db.execute("INSERT OR IGNORE INTO quarantine VALUES(?,?,?,?)",
                            (hashlib.sha256(blob.encode()).hexdigest(),
                             "CONTRADICTORY_DUPLICATE: fill_id seen before with different values; first copy kept",
                             now, blob))
        return False

    def quarantined_tickers(self):
        rows = self.db.execute("""
            SELECT COALESCE(json_extract(raw, '$.ticker'), json_extract(raw, '$.market_ticker')) FROM quarantine
               WHERE raw_sha NOT IN (SELECT raw_sha FROM quarantine_resolved)
            UNION SELECT f.ticker FROM fills f JOIN quarantine q
               ON f.fill_id = COALESCE(json_extract(q.raw, '$.fill_id'), json_extract(q.raw, '$.trade_id'))
               WHERE q.raw_sha NOT IN (SELECT raw_sha FROM quarantine_resolved)
        """)
        return {ticker for (ticker,) in rows if isinstance(ticker, str)}

    def add_settlement(self, raw, now):
        ticker, result = raw.get("ticker"), raw.get("market_result")
        if not isinstance(ticker, str) or not ticker.startswith(SERIES_PREFIX) or result not in ("yes", "no"):
            return False
        try:
            settled = parse_time({"created_time": raw.get("settled_time")})
        except (AccountError, ValueError, OverflowError):
            return False
        close = market_close_ts(ticker)
        if settled > now + 5 or (close is not None and settled < close):
            return False
        blob = json.dumps(raw, sort_keys=True)
        cur = self.db.execute("INSERT OR IGNORE INTO settlements VALUES(?,?,?,?,?,?,?)",
                              (ticker, result, raw.get("revenue"), str(raw.get("fee_cost")), settled, now, blob))
        if cur.rowcount == 1:
            return True
        prior = self.db.execute("SELECT market_result FROM settlements WHERE ticker=?", (ticker,)).fetchone()
        if prior != (result,):
            quarantine = self.db.execute("INSERT OR IGNORE INTO quarantine VALUES(?,?,?,?)",
                                         (hashlib.sha256(blob.encode()).hexdigest(),
                                          "CONTRADICTORY_SETTLEMENT: first copy retained", now, blob))
            return quarantine.rowcount == 1
        return False

    def fills(self):
        cols = ("fill_id", "ticker", "outcome", "count", "yes_price", "no_price", "fee", "exchange_ts", "order_id",
                "received_at")
        out = []
        for r in self.db.execute(f"SELECT {','.join(cols)} FROM fills"):
            d = dict(zip(cols, r))
            for k in ("count", "yes_price", "no_price", "fee"):
                d[k] = Decimal(d[k])
            out.append(d)
        return out

    def settlements(self):
        excluded = self.quarantined_tickers()
        return {t: {"market_result": r, "settled_ts": s, "revenue_cents": rev}
                for t, r, s, rev in self.db.execute(
                    "SELECT ticker, market_result, settled_ts, revenue_cents FROM settlements") if t not in excluded}

    def latest_fill_ts(self):
        return self.db.execute("SELECT MAX(exchange_ts) FROM fills").fetchone()[0]

    def has_event(self, key, ticker, family, identifier):
        if self.db.execute("SELECT 1 FROM events WHERE event_key=?", (key,)).fetchone():
            return True
        legacy = {"BUY": ("BUY", "BUY_ADD"), "SELL": ("SELL", "SELL_CLOSE"),
                  "SETTLED": ("SETTLED", "SETTLED")}[family]
        tail = "|" + identifier
        return self.db.execute(
            "SELECT 1 FROM events WHERE ticker=? AND kind IN (?,?) AND substr(event_key,-?)=? LIMIT 1",
            (ticker, *legacy, len(tail), tail),
        ).fetchone() is not None

    def record_event(self, key, now, kind, ticker, cycle_id, fill_ts, notified, detail):
        cur = self.db.execute("INSERT OR IGNORE INTO events(event_key,ts,kind,ticker,cycle_id,fill_ts,notified,"
                              "detail) VALUES(?,?,?,?,?,?,?,?)", (key, now, kind, ticker, cycle_id, fill_ts,
                                                                    int(notified), json.dumps(detail, default=str)))
        return cur.rowcount == 1


# ---------------------------------------------------------------------------------------------- messages
def _c(p):
    return contract_percent(None if p is None else float(p))


def _m(x):
    return "—" if x is None else f"{'+' if x >= 0 else '-'}${abs(float(x)):.2f}"


def _q(x):
    return f"{float(x):g}"


def _t(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%M:%S UTC")


LOCAL_TZ = "America/Denver"   # owner's clock; MST/MDT from the tz database (UTC stays the stored value)


def local_time(ts):
    from zoneinfo import ZoneInfo
    d = datetime.fromtimestamp(ts, timezone.utc).astimezone(ZoneInfo(LOCAL_TZ))
    return d.strftime("%I:%M:%S %p %Z").lstrip("0")


def market_label(ticker):
    close = market_close_ts(ticker or "")
    return f"BTC 15M closes {local_time(close)}" if close is not None else (ticker or "BTC 15M")


def fill_message(kind, c, ev, received_at):
    """Two short lines, facts only, from authenticated fill/settlement records (no model content)."""
    side, mk = c["side"], market_label(c["ticker"])
    when = local_time(ev["ts"])                       # the exchange's fill time, shown in Mountain Time
    if kind in ("BUY", "BUY_ADD"):
        invested = Decimal(str(ev["qty"])) * Decimal(str(ev["price"])) + Decimal(str(ev["fee"]))
        head = "📍 POSITION CONFIRMED" if kind == "BUY" else "📍 POSITION ADDED"
        tail = (f"{mk} · MONITORING FOR EXIT" if kind == "BUY" else
                f"NOW {_q(ev['qty_after'])} @ {_c(ev.get('avg_entry', c['avg_entry']))} avg · {mk}")
        return (f"{head}\nBOUGHT: {side} · TIME: {when}\n"
                f"ENTRY: {_c(ev['price'])} · CONTRACTS: {_q(ev['qty'])} · INVESTED: ${float(invested):.2f}\n{tail}")
    if kind == "SETTLED":
        return (f"SETTLED {side} × {_q(ev['qty'])} — {_c(ev['price'])} · NET {_m(c['realized'])}\n"
                f"TIME: {when} · market result {ev.get('market_result', '').upper()} · whole position after fees · {mk}")
    left = "POSITION CLOSED" if kind == "SELL_CLOSE" else f"{_q(ev['qty_after'])} left"
    total = f" · total {_m(c['realized'])}" if kind == "SELL_CLOSE" and c["realized"] != ev["realized"] else ""
    result = "PROFIT" if ev["realized"] > 0 else "LOSS" if ev["realized"] < 0 else "FLAT"
    return (f"💵 SOLD: {side} · TIME: {when}\n"
            f"PRICE: {_c(ev['price'])} × {_q(ev['qty'])} · NET {_m(ev['realized'])} ({result}, after fees)\n"
            f"{mk} · {left}{total}")


def order_message(family, c, evs):
    """One notice for several fills of the same Kalshi order: total quantity, weighted-average price, total net."""
    side, mk = c["side"], market_label(c["ticker"])
    qty = sum(Decimal(str(e["qty"])) for e in evs)
    avg = sum(Decimal(str(e["qty"])) * Decimal(str(e["price"])) for e in evs) / qty
    when = local_time(min(e["ts"] for e in evs))
    n = len(evs)
    if family == "BUY":
        invested = sum(Decimal(str(e["qty"])) * Decimal(str(e["price"])) + Decimal(str(e["fee"])) for e in evs)
        head = "📍 POSITION CONFIRMED" if any(e["kind"] == "BUY" for e in evs) else "📍 POSITION ADDED"
        return (f"{head}\nBOUGHT: {side} · TIME: {when}\n"
                f"ENTRY: {_c(avg)} avg · CONTRACTS: {_q(qty)} ({n} fills) · INVESTED: ${float(invested):.2f}\n"
                f"{mk} · MONITORING FOR EXIT")
    net = sum(Decimal(str(e["realized"])) for e in evs)
    result = "PROFIT" if net > 0 else "LOSS" if net < 0 else "FLAT"
    closed = any(e["kind"] == "SELL_CLOSE" for e in evs)
    left = "POSITION CLOSED" if closed else f"{_q(evs[-1]['qty_after'])} left"
    return (f"💵 SOLD: {side} · TIME: {when}\n"
            f"PRICE: {_c(avg)} avg × {_q(qty)} ({n} fills) · NET {_m(net)} ({result}, after fees)\n"
            f"{mk} · {left}")


def account_message(title, detail):
    return f"⚠️ ACCOUNT SYNC {title}\n{detail}"


# ---------------------------------------------------------------------------------------------- state
def _f(x):
    return None if x is None else float(x)


def cycle_view(c):
    return {"cycle_id": c["cycle_id"], "ticker": c["ticker"], "side": c["side"], "status": c["status"],
            "qty": _f(c["qty"]), "avg_entry": _f(c["avg_entry"]), "open_entry_fees": _f(c["open_entry_fees"]),
            "bought": _f(c["bought"]), "avg_buy_price": _f(c["avg_buy_price"]), "sold": _f(c["sold"]),
            "fees": _f(c["fees"]), "realized": _f(c["realized"]), "opened_at": c["opened_ts"],
            "closed_at": c["closed_ts"], "close_reason": c["close_reason"],
            "market_closes_at": market_close_ts(c["ticker"]),
            "events": [{k: (_f(v) if isinstance(v, Decimal) else v) for k, v in e.items()} for e in c["events"]]}


class Syncer:
    """One process. All network goes through ReadOnlyTransport (GET + allowlist)."""

    def __init__(self, store, outbox=None, transport=None, key_id=None, clock=time.time):
        self.store, self.outbox, self.transport, self.key_id, self.clock = store, outbox, transport, key_id, clock
        self.status, self.reason, self.subaccount = "NOT_CONFIGURED", "no read-only key configured", 0
        self.next = {"scope": 0.0, "fills": 0.0, "positions": 0.0, "settlements": 0.0}
        self.ok = {"scope": None, "fills": None, "positions": None, "settlements": None}
        self.backoff, self.errors, self.account_positions = 0.0, [], {}
        self.position_snapshot_at, self.alerted_stale, self.started = None, False, clock()
        self.cycles = []
        self.dirty = True
        self.pending_notices = False
        self.retry_at = 0.0

    def _err(self, msg):
        self.errors = (self.errors + [f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {msg}"])[-6:]

    def tick(self):
        now = self.clock()
        if self.transport is None or now < self.retry_at:
            return
        try:
            if now >= self.next["scope"]:
                st, info = verify_read_only(self.transport, self.key_id)
                self.next["scope"] = now + (SCOPE_CHECK_S if st == "READ_ONLY_VERIFIED" else 60)
                self.status = st
                if st == "READ_ONLY_VERIFIED" and not self.store.bind(self.key_id, info):
                    self.status, self.reason = "ACCOUNT_STORE_UNBOUND", "account journal identity could not be verified"
                    self.cycles = []
                    self.account_positions = {}
                    self.position_snapshot_at = None
                elif st == "READ_ONLY_VERIFIED":
                    self.subaccount, self.reason, self.ok["scope"] = info, None, now
                else:
                    self.reason = info
            if self.status != "READ_ONLY_VERIFIED":
                return
            scoped = {"subaccount": self.subaccount}
            positions_refreshed = False
            if now >= self.next["fills"]:
                last = self.store.latest_fill_ts()
                floor = (last - 300) if last else (now - HISTORY_S)
                for raw in self.transport.pages("/trade-api/v2/portfolio/fills", "fills",
                                                dict(scoped, min_ts=int(max(floor, now - HISTORY_S)))):
                    self.dirty |= self.store.add_fill(raw, self.clock())
                self.ok["fills"] = self.clock()
                self.next["fills"] = now + FILL_POLL_S
                if self.dirty or self.pending_notices:
                    self.next["positions"] = now          # confirm a new fill against Kalshi's position now
            if now >= self.next["settlements"]:
                for raw in self.transport.pages("/trade-api/v2/portfolio/settlements", "settlements",
                                                dict(scoped, min_ts=int(now - 2 * HISTORY_S))):
                    self.dirty |= self.store.add_settlement(raw, self.clock())
                self.ok["settlements"] = self.clock()
                self.next["settlements"] = now + SETTLEMENTS_POLL_S
            if now >= self.next["positions"]:
                pos = self.transport.pages("/trade-api/v2/portfolio/positions", "market_positions", scoped)
                positions = {}
                for p in pos:
                    ticker = p.get("ticker")
                    if not isinstance(ticker, str) or not ticker:
                        raise AccountError("malformed position ticker")
                    if not ticker.startswith(SERIES_PREFIX):
                        continue
                    if ticker in positions:
                        raise AccountError("duplicate position ticker")
                    positions[ticker] = dec(p.get("position_fp"), "position")
                self.account_positions = positions
                self.position_snapshot_at = self.ok["positions"] = self.clock()
                self.next["positions"] = now + POSITIONS_POLL_S
                positions_refreshed = True
            if self.dirty or self.pending_notices:        # pending: re-check every tick (order settle, snapshot)
                self.rebuild(now)
                self.dirty = False
            self.backoff = 0.0
        except RateLimited as exc:
            self.backoff = min(30.0, max(2.0, self.backoff * 2))
            self.retry_at = self.clock() + self.backoff
            self._err(str(exc))
        except AccountError as exc:
            self.backoff = min(30.0, max(2.0, self.backoff * 2))
            self.retry_at = self.clock() + self.backoff
            self._err(str(exc))
            if "PERMISSION_DENIED" in str(exc):
                self.status, self.reason = "PERMISSION_DENIED", str(exc)
                self.next["scope"] = now + 60

    def rebuild(self, now):
        fills = self.store.fills()
        self.cycles = build_positions(fills, self.store.settlements())
        received = {f["fill_id"]: f["received_at"] for f in fills}
        last_receipt = {}
        for fill in fills:
            ticker = fill["ticker"]
            last_receipt[ticker] = max(last_receipt.get(ticker, 0), fill["received_at"])
        quarantined = self.store.quarantined_tickers()
        tracked = {c["ticker"]: c["qty"] * (1 if c["side"] == "UP" else -1)
                   for c in self.cycles if c["status"] == "OPEN"}
        self.pending_notices = False
        announce = []                                    # fresh facts to send, grouped per order below
        for c in self.cycles:
            for ev in c["events"]:
                family = ev["kind"].split("_", 1)[0]
                identifier = ev["fill_id"] or "settle"
                key = f"FACT|{c['ticker']}|{family}|{identifier}"
                seen = received.get(ev["fill_id"], now)
                fresh = -5 <= now - ev["ts"] <= NOTIFY_MAX_FILL_AGE_S and seen >= ev["ts"] - 5
                ticker = c["ticker"]
                positions_match = (
                    self.position_snapshot_at is not None
                    and self.position_snapshot_at >= last_receipt.get(ticker, 0)
                    and tracked.get(ticker, D0) == self.account_positions.get(ticker, D0)
                )
                if fresh and ticker in quarantined:
                    continue
                if fresh and not positions_match:
                    self.pending_notices = True
                    continue
                if self.store.has_event(key, ticker, family, identifier):
                    continue
                if self.outbox is not None:
                    try:
                        self.outbox.invalidate_position(ticker, c["cycle_id"])
                    except sqlite3.Error as exc:
                        self._err(f"outbox invalidation {type(exc).__name__}")
                if fresh and self.outbox is not None:
                    announce.append((c, ev, key, family, seen))
                    continue
                self.store.record_event(key, now, ev["kind"], ticker, c["cycle_id"], ev["ts"], False,
                                        {"qty": ev["qty"], "price": ev["price"], "received_at": seen})
        # Partial fills of ONE order (same cycle, same buy/sell family, same Kalshi order id) -> one notice.
        groups = {}
        for item in announce:
            c, ev, key, family, seen = item
            gid = (c["cycle_id"], family, ev.get("order_id") or ev["fill_id"])
            groups.setdefault(gid, []).append(item)
        for (cycle_id, family, order), items in groups.items():
            c = items[0][0]
            evs = [ev for _, ev, _, _, _ in items]
            seen = max(s for _, _, _, _, s in items)
            if self.clock() - max(e["ts"] for e in evs) < ORDER_SETTLE_S:
                # more fills of this order may still arrive in the next poll: wait so they share ONE notice
                self.pending_notices = True
                continue
            if len(items) == 1:
                ev = evs[0]
                kind = "REAL_FILL" if ev["kind"] in ("BUY", "BUY_ADD", "SELL") else "REAL_CLOSED"
                text, okey = fill_message(ev["kind"], c, ev, seen), "REAL|" + items[0][2]
            else:
                closed = any(e["kind"] == "SELL_CLOSE" for e in evs)
                kind = "REAL_CLOSED" if closed else "REAL_FILL"
                text, okey = order_message(family, c, evs), f"REAL|ORDER|{c['ticker']}|{family}|{order}"
            queued = self._queue(kind, okey, text, ticker=c["ticker"],
                                 expires_at=min(e["ts"] for e in evs) + NOTIFY_MAX_FILL_AGE_S)
            if not queued:
                self.pending_notices = True
                continue
            for _, ev, key, _, s in items:
                self.store.record_event(key, now, ev["kind"], c["ticker"], c["cycle_id"], ev["ts"], True,
                                        {"qty": ev["qty"], "price": ev["price"], "received_at": s,
                                         "order_notice": okey})

    def _queue(self, kind, key, text, ticker=None, expires_at=None):
        if self.outbox is None:
            return False
        try:
            # A duplicate outbox key means the earlier enqueue already succeeded.
            self.outbox.queue(self.clock(), kind, key, text, ticker=ticker, book="account",
                              expires_at=expires_at)
            return True
        except sqlite3.Error as exc:
            self._err(f"outbox {type(exc).__name__}")
            return False

    def reconcile(self, c):
        """Authoritative position_fp vs the replayed fills (only once the snapshot post-dates the latest fill)."""
        if c["status"] != "OPEN":
            return "CLOSED"
        if self.position_snapshot_at is None:
            return "PENDING"
        last_rx = max((e["ts"] for e in c["events"]), default=0)
        latest = self.store.db.execute("SELECT MAX(received_at) FROM fills WHERE ticker=?", (c["ticker"],)).fetchone()[0]
        if latest and self.position_snapshot_at < latest + 2:
            return "PENDING"
        if c["ticker"] in self.store.quarantined_tickers():
            return "MISMATCH (a fill record for this market was quarantined)"
        acct = self.account_positions.get(c["ticker"], D0)
        mine = c["qty"] if c["side"] == "UP" else -c["qty"]
        close = market_close_ts(c["ticker"])
        if acct == 0 and close is not None and self.clock() >= close and last_rx < close:
            return "AWAITING_SETTLEMENT"
        return "RECONCILED" if acct == mine else f"MISMATCH (account {_q(acct)} vs fills {_q(mine)})"

    def health(self, now):
        if self.status != "READ_ONLY_VERIFIED":
            return self.status
        if self.dirty:
            return "STALE"
        age = now - (self.ok["fills"] or 0)
        positions_age = now - (self.ok["positions"] or 0)
        return "CONNECTED" if 0 <= age <= STALE_S and 0 <= positions_age <= STALE_S else "STALE"

    def state(self, now):
        h = self.health(now)
        open_, closed = [], []
        quarantined = self.store.quarantined_tickers()
        for c in self.cycles:
            v = cycle_view(c)
            v["reconciliation"] = self.reconcile(c)
            if c["status"] == "OPEN":
                open_.append(v)
            elif c["ticker"] not in quarantined:
                closed.append(v)
        tracked = {c["ticker"] for c in open_}
        for ticker, signed in self.account_positions.items():
            if signed and ticker not in tracked:
                open_.append({
                    "cycle_id": f"unmatched:{ticker}", "ticker": ticker,
                    "side": "UP" if signed > 0 else "DOWN", "qty": float(abs(signed)), "avg_entry": None,
                    "market_closes_at": market_close_ts(ticker),
                    "reconciliation": "MISMATCH (exchange position has no matching open fill history)",
                })
        rows = self.store.db.execute(
            "SELECT received_at - exchange_ts FROM fills WHERE received_at >= ? "
            "AND received_at - exchange_ts BETWEEN 0 AND ? ORDER BY received_at DESC LIMIT 50",
            (now - 7 * 86400, NOTIFY_MAX_FILL_AGE_S)).fetchall()
        lat = sorted(r[0] for r in rows)
        day0 = now - (now % 86400)
        return {"updated_at": now, "health": h, "status": self.status, "reason": self.reason,
                "policy": "READ ONLY: GET on fills/positions/settlements/api_keys only; no order capability",
                "last_ok": self.ok, "errors": self.errors, "open": open_, "closed": closed[-20:],
                "realized_today": sum(c["realized"] for c in closed if (c["closed_at"] or 0) >= day0),
                "quarantined": self.store.db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0],
                "detect_latency_s": {"n": len(lat), "median": lat[len(lat) // 2] if lat else None,
                                     "max": lat[-1] if lat else None},
                "poll_s": {"fills": FILL_POLL_S, "positions": POSITIONS_POLL_S, "settlements": SETTLEMENTS_POLL_S}}


OUTAGE_AFTER_S = 15.0      # account data must be stale this long before ONE outage notice
RECOVERY_AFTER_S = 10.0    # and fresh this long before ONE recovery notice


class OutageWatch:
    """Debounced account-sync outage state: one notice when an outage is confirmed, one when it is over."""

    def __init__(self):
        self.down_since, self.up_since, self.alerted = None, None, False

    def update(self, now, down, detail=""):
        if down:
            self.up_since = None
            self.down_since = self.down_since if self.down_since is not None else now
            if not self.alerted and now - self.down_since >= OUTAGE_AFTER_S:
                self.alerted = True
                return ("ACCOUNT_STALE|%d" % int(self.down_since),
                        account_message("DATA STALE", f"Positions unverified: {detail}. One notice per outage."))
            return None
        self.down_since = None
        self.up_since = self.up_since if self.up_since is not None else now
        if self.alerted and now - self.up_since >= RECOVERY_AFTER_S:
            self.alerted = False
            return ("ACCOUNT_RECOVERED|%d" % int(now), account_message("RECOVERED", "Read-only account sync is current again."))
        return None


def data_freshness(state, now, worker_tick_at):
    """Account-data health at write time, independent of the heartbeat: fills AND positions must have been read
    successfully within STALE_S, and the polling worker must still be cycling."""
    if state.get("status") != "READ_ONLY_VERIFIED":
        return state.get("health") or state.get("status"), state.get("reason")
    ok = state.get("last_ok") or {}
    ages = {k: (now - ok[k]) if ok.get(k) else None for k in ("fills", "positions")}
    if worker_tick_at is None or now - worker_tick_at > STALE_S:
        return "STALE", "account polling stalled"
    stale = {k: a for k, a in ages.items() if a is None or not 0 <= a <= STALE_S}
    if stale:
        return "STALE", "last successful " + ", ".join(f"{k} read {a:.0f} s ago" if a is not None else f"{k} never read"
                                                     for k, a in stale.items())
    return state.get("health"), state.get("reason")


def write_state(state, path=None):
    path = Path(path) if path else HOME / "account_state.json"
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w") as handle:
        if os.name == "posix":
            os.fchmod(handle.fileno(), 0o600)
        json.dump(state, handle, default=str, allow_nan=False)
    os.replace(tmp, path)


def run():
    store = Store()
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import scalp_notify
        outbox = scalp_notify.Outbox(HOME / "notify.sqlite3")
    except Exception:  # noqa: BLE001 - alerts optional; the dashboard state still updates
        outbox = None
    import threading
    syncer, shared, lock = Syncer(store, outbox), {"state": None, "tick_at": None}, threading.Lock()

    def worker():
        """All Kalshi requests and journal work happen here; a slow request never stops the heartbeat."""
        loaded_for = None
        while True:
            now = time.time()
            env = read_env_file()
            if env is None:
                syncer.transport, loaded_for = None, None
                syncer.status, syncer.reason = "NOT_CONFIGURED", "no read-only key configured on the server"
            elif loaded_for != env:
                try:
                    syncer.transport = ReadOnlyTransport(env["KALSHI_READONLY_KEY_ID"],
                                                         load_signer(env["KALSHI_READONLY_KEY_FILE"]))
                    syncer.key_id, loaded_for = env["KALSHI_READONLY_KEY_ID"], env
                    syncer.next["scope"] = 0.0
                except AccountError as exc:
                    syncer.transport, loaded_for = None, None
                    syncer.status, syncer.reason = "KEY_UNUSABLE", str(exc)
            try:
                syncer.tick()
                st = syncer.state(time.time())
                with lock:
                    shared["state"], shared["tick_at"] = st, time.time()
            except Exception as exc:  # noqa: BLE001 - keep polling; the heartbeat reports the stall
                syncer._err(f"worker {type(exc).__name__}")
            time.sleep(max(0.2, 0.5 - (time.time() - now)))

    threading.Thread(target=worker, name="account-poll", daemon=True).start()
    watch, notices = OutageWatch(), None
    try:
        import scalp_notify
        notices = scalp_notify.Outbox(HOME / "notify.sqlite3")      # the heartbeat thread's own connection
    except Exception:  # noqa: BLE001
        notices = None
    while True:
        now = time.time()
        with lock:
            st, tick_at = dict(shared["state"] or {"status": syncer.status, "reason": syncer.reason,
                                                   "health": syncer.status, "open": [], "closed": [],
                                                   "last_ok": dict(syncer.ok)}), shared["tick_at"]
        health, reason = data_freshness(st, now, tick_at)
        st.update(updated_at=now, heartbeat_at=now, worker_tick_at=tick_at, health=health, reason=reason,
                  data_age_s={k: (round(now - v, 2) if v else None) for k, v in (st.get("last_ok") or {}).items()})
        if st.get("status") == "READ_ONLY_VERIFIED":
            event = watch.update(now, health != "CONNECTED", reason or "account data not current")
            if event is not None and notices is not None:
                try:
                    notices.queue(now, "ACCOUNT_SYNC", event[0], event[1])
                except sqlite3.Error:
                    pass
        try:
            write_state(st)
        except (OSError, ValueError):
            pass
        time.sleep(max(0.1, 0.5 - (time.time() - now)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--check", action="store_true", help="verify the configured key is read-only (prints status only)")
    a = ap.parse_args(argv)
    if a.check:
        env = read_env_file()
        if env is None:
            print("NOT_CONFIGURED: no private read-only key settings file")
            return 1
        try:
            t = ReadOnlyTransport(env["KALSHI_READONLY_KEY_ID"], load_signer(env["KALSHI_READONLY_KEY_FILE"]))
            st, info = verify_read_only(t, env["KALSHI_READONLY_KEY_ID"])
        except AccountError as exc:
            print("ERROR:", exc)
            return 1
        print(st, "" if st == "READ_ONLY_VERIFIED" else info)
        return 0 if st == "READ_ONLY_VERIFIED" else 1
    if a.run:
        run()
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
