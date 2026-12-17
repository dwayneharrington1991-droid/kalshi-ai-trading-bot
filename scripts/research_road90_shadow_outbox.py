"""Durable local research messages with mock-only delivery and no network path."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from research_road90_delivery import MockTransport
from scalp_alert_preview import contract_percent
from research_road90_shadow_scanner import HORIZONS, MAX_ASK, SHA, SIDES, ScanRecord, digest, encode, finite, price, token

KINDS = {"SCALP_CALL": "SCALP CALL", "SELL_WATCH": "SELL WATCH", "FLIP_WARNING": "FLIP WARNING"}
EXPIRY_S = {"SCALP_CALL": 10, "SELL_WATCH": 15, "FLIP_WARNING": 5}
QUIET_S = {"SCALP_CALL": 10, "SELL_WATCH": 10, "FLIP_WARNING": 5}
FLIP_HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)


@dataclass(frozen=True)
class Notice:
    kind: str
    market_ticker: str
    side: str
    decision_t: float
    emitted_at: float
    close_t: float
    quote_at: float
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    horizon_s: int
    model_digest: str
    probability: float | None = None
    future_bid: float | None = None
    target_bid: float | None = None
    target_mode: str | None = None
    target: float | None = None
    estimated_seconds: float | None = None
    expected_net: float | None = None
    conditional_net: float | None = None
    research_only: bool = True
    alert: bool = False
    order: bool = False

    def validate(self):
        if (self.kind not in KINDS or not token(self.market_ticker) or self.side not in SIDES
                or not token(self.model_digest, SHA) or self.research_only is not True
                or self.alert is not False or self.order is not False):
            raise ValueError("invalid research notice identity")
        times = self.quote_at, self.decision_t, self.emitted_at, self.close_t
        if (not all(map(finite, times)) or not 0 < self.quote_at <= self.decision_t <= self.emitted_at < self.close_t
                or self.close_t - self.decision_t > 900):
            raise ValueError("invalid research notice clocks")
        if (not price(self.bid) or not price(self.ask) or self.bid > self.ask
                or not finite(self.bid_size) or not finite(self.ask_size) or min(self.bid_size, self.ask_size) < 1):
            raise ValueError("unexecutable quote")
        if (type(self.horizon_s) is not int or not 0 < self.horizon_s <= max(HORIZONS)
                or (self.probability is not None and (not finite(self.probability) or not 0 <= self.probability <= 1))
                or (self.future_bid is not None and not price(self.future_bid))
                or (self.target_bid is not None and not price(self.target_bid))
                or (self.estimated_seconds is not None
                    and (not finite(self.estimated_seconds) or not 0 < self.estimated_seconds <= self.horizon_s))
                or any(value is not None and not finite(value) for value in (self.expected_net, self.conditional_net))):
            raise ValueError("invalid research notice values")
        if self.kind == "SCALP_CALL":
            if (self.ask > MAX_ASK or self.horizon_s not in HORIZONS or self.probability is None
                    or self.future_bid is None or self.future_bid <= self.ask
                    or self.expected_net is None or self.expected_net <= 0
                    or self.decision_t + self.horizon_s >= self.close_t):
                raise ValueError("scalp criteria unmet")
            if self.target_bid is None and (self.target_mode != "net_increment" or not finite(self.target)
                                            or self.target <= 0):
                raise ValueError("scalp target missing")
        if self.kind == "FLIP_WARNING":
            if self.horizon_s not in FLIP_HORIZONS or self.probability is None:
                raise ValueError("unqualified advance warning")

    @property
    def id(self):
        return digest([self.kind, self.market_ticker, self.side, self.decision_t])

    def expiry(self, fresh_s):
        return min(self.close_t, self.decision_t + EXPIRY_S[self.kind], self.quote_at + fresh_s)


def format_notice(notice):
    notice.validate()
    lines = [f"{KINDS[notice.kind]} — TESTING"]
    if notice.kind == "SCALP_CALL":
        target = (contract_percent(notice.target_bid) if notice.target_bid is not None
                  else f"+{100 * notice.target:g} percentage points after fees")
        lines.append(f"{notice.market_ticker} {notice.side} · Ask {contract_percent(notice.ask)} · "
                     f"{notice.horizon_s}s bid forecast {contract_percent(notice.future_bid)}")
        timing = f" · hit ETA {notice.estimated_seconds:g}s" if notice.estimated_seconds is not None else ""
        lines.append(f"Target {target} · P(hit) {notice.probability:.1%}{timing} · "
                     f"est. net ${notice.expected_net:+.2f}/contract")
    elif notice.kind == "SELL_WATCH":
        lines.append(f"{notice.market_ticker} {notice.side} · Bid {contract_percent(notice.bid)} · "
                     f"visible size {notice.bid_size:g}")
        if notice.conditional_net is not None:
            lines.append(f"If filled · est. net ${notice.conditional_net:+.2f}")
    else:
        lines.append(f"{notice.market_ticker} {notice.side} · Bid {contract_percent(notice.bid)} · "
                     f"{notice.horizon_s}s warning window")
        lines.append(f"P(rebound onset) {notice.probability:.1%}")
    return "\n".join(lines)


class Outbox:
    """One local database per study, with a caller-pinned digest allowlist and mock transport only."""

    def __init__(self, database, digests_by_kind, *, fresh_s=5):
        self.database = Path(database)
        if not finite(fresh_s) or not 0 < fresh_s <= 10:
            raise ValueError("invalid freshness policy")
        self.fresh_s = fresh_s
        self.allowed = {kind: frozenset(values) for kind, values in digests_by_kind.items()}
        if any(kind not in KINDS or not values or any(not token(value, SHA) for value in values)
               for kind, values in self.allowed.items()):
            raise ValueError("invalid research roster")
        config = digest([fresh_s, {kind: sorted(values) for kind, values in self.allowed.items()}])
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS outbox_config (
                  singleton INTEGER PRIMARY KEY CHECK(singleton=1), digest TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notices (
                  id TEXT PRIMARY KEY, kind TEXT NOT NULL, market TEXT NOT NULL, side TEXT NOT NULL,
                  decision REAL NOT NULL, expires REAL NOT NULL, body TEXT NOT NULL, body_digest TEXT NOT NULL,
                  state TEXT NOT NULL, attempts INTEGER NOT NULL, latency REAL
                );
                CREATE INDEX IF NOT EXISTS notices_pending ON notices(state, kind, decision);
                CREATE INDEX IF NOT EXISTS notices_interval ON notices(kind, market, side, decision);
            """)
            db.execute("INSERT OR IGNORE INTO outbox_config VALUES (1, ?)", (config,))
            if db.execute("SELECT digest FROM outbox_config WHERE singleton = 1").fetchone()[0] != config:
                raise ValueError("outbox configuration mismatch")

    def put_scan(self, scan, *, now):
        if (not isinstance(scan, ScanRecord) or scan.call != "positive" or scan.abstention_reason is not None
                or scan.quote is None or scan.future_bid is None or scan.expected_net is None or scan.expected_net <= 0):
            return "suppressed"
        quote = scan.quote
        return self.put(Notice(
            "SCALP_CALL", scan.market_ticker, scan.side, scan.decision_t, scan.emitted_at, scan.close_t,
            quote.observed_at, quote.bid, quote.ask, quote.bid_size, quote.ask_size, scan.horizon_s,
            scan.model_digest, probability=scan.probability, future_bid=scan.future_bid, target_bid=scan.target_bid,
            target_mode=scan.target_mode, target=scan.target, estimated_seconds=scan.estimated_seconds,
            expected_net=scan.expected_net, research_only=scan.research_only, alert=scan.alert, order=scan.order,
        ), now=now)

    def put_monitor(self, record, *, now):
        if record.get("kind") not in {"SELL_WATCH", "FLIP_WARNING"} or record.get("eligible") is not True:
            return "suppressed"
        if record.get("kind") == "FLIP_WARNING" and record.get("warning_type") != "anticipatory":
            return "suppressed"
        quote = record["quote"]
        return self.put(Notice(
            record["kind"], record["market_ticker"], record["side"], record["decision_t"],
            record["emitted_at"], record["close_t"], quote.get("observed_at", quote["received_at"]),
            quote["bid"], quote["ask"], quote["bid_size"], quote["ask_size"], record["horizon_s"],
            record["model_digest"], probability=record.get("probability"), expected_net=record.get("expected_net"),
            conditional_net=record.get("conditional_net"), research_only=record.get("research_only"),
            alert=record.get("alert"), order=record.get("order"),
        ), now=now)

    def put(self, notice, *, now):
        notice.validate()
        if not finite(now) or not notice.emitted_at <= now:
            raise ValueError("invalid queue clock")
        if notice.model_digest not in self.allowed.get(notice.kind, ()):
            return "unverified_model"
        expires = notice.expiry(self.fresh_s)
        if now >= expires:
            return "expired"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                "SELECT 1 FROM notices WHERE kind=? AND market=? AND side=? AND "
                "(decision BETWEEN ? AND ?) LIMIT 1",
                (notice.kind, notice.market_ticker, notice.side, notice.decision_t - QUIET_S[notice.kind],
                 notice.decision_t + QUIET_S[notice.kind])
            ).fetchone()
            if duplicate:
                return "duplicate"
            payload = asdict(notice)
            db.execute("INSERT INTO notices VALUES (?,?,?,?,?,?,?,?,'pending',0,NULL)",
                       (notice.id, notice.kind, notice.market_ticker, notice.side, notice.decision_t, expires,
                        encode(payload), digest(payload)))
        return "queued"

    def drain_mock(self, mock, *, now, limit=100):
        """Drain fresh records and favor FLIP across kinds. A retryable mock failure does not mark delivery."""
        if type(mock) is not MockTransport:
            raise ValueError("only the in-process mock transport is accepted")
        if not finite(now) or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid delivery limits")
        results = []
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE notices SET state='expired' WHERE state='pending' AND expires <= ?", (now,))
            records = db.execute("SELECT id, body, body_digest, attempts FROM notices "
                                 "WHERE state='pending' AND decision <= ? "
                                 "ORDER BY CASE kind WHEN 'FLIP_WARNING' THEN 0 WHEN 'SELL_WATCH' THEN 1 ELSE 2 END, "
                                 "decision, id LIMIT ?", (now, limit)).fetchall()
            for ident, body, payload_digest, attempts in records:
                payload = json.loads(body)
                if digest(payload) != payload_digest:
                    raise ValueError("notice payload integrity mismatch")
                notice = Notice(**payload)
                if notice.emitted_at > now:
                    continue
                if notice.model_digest not in self.allowed.get(notice.kind, ()) or notice.id != ident:
                    raise ValueError("notice identity mismatch")
                if now >= notice.expiry(self.fresh_s):
                    db.execute("UPDATE notices SET state='expired' WHERE id=?", (ident,))
                    continue
                try:
                    mock.send(format_notice(notice))
                except RuntimeError:
                    db.execute("UPDATE notices SET attempts=? WHERE id=?", (attempts + 1, ident))
                    results.append({"id": ident, "status": "retry"})
                else:
                    latency = now - notice.decision_t
                    db.execute("UPDATE notices SET state='sent', attempts=?, latency=? WHERE id=?",
                               (attempts + 1, latency, ident))
                    results.append({"id": ident, "status": "sent", "latency_s": latency})
        return results

    def put_and_mock_flip(self, record, mock, *, now):
        """Queue and mock-dispatch an eligible FLIP on the callback path, without a scalp tick."""
        if record.get("kind") != "FLIP_WARNING":
            raise ValueError("not a flip warning")
        if type(mock) is not MockTransport:
            raise ValueError("only the in-process mock transport is accepted")
        status = self.put_monitor(record, now=now)
        return status, self.drain_mock(mock, now=now) if status == "queued" else []
