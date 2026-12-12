"""Local, restart-safe research scanner. A caller supplies ticks and independently fitted forecasts.

No data source, production model, delivery transport, or execution action is owned by this module.
Prices are in dollars per contract. Time fields are receipt-epoch seconds, and horizons are elapsed seconds.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

SIDES = ("UP", "DOWN")
HORIZONS = (120, 180, 210, 240, 270, 300)
MAX_ASK = .70
GROSS_INCREMENTS = (.05, .10, .15, .20, .25, .30, .35, .40)
NET_INCREMENTS = (.01, .03, .05, .10, .15, .20)
ABSOLUTE_BIDS = (.60, .65, .70, .75)
SHA = re.compile(r"[0-9a-f]{64}\Z")
ID = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def price(value):
    return finite(value) and 0 < value < 1


def token(value, pattern=ID):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SideQuote:
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    observed_at: float
    received_at: float

    def refusal(self, decision_t, fresh_s):
        if (not price(self.bid) or not price(self.ask) or self.bid > self.ask
                or not finite(self.bid_size) or not finite(self.ask_size)
                or min(self.ask_size, self.bid_size) < 1):
            return "no_executable_quote"
        if (not finite(self.observed_at) or not finite(self.received_at)
                or not 0 < self.observed_at <= self.received_at <= decision_t):
            return "quote_clock_invalid"
        if decision_t - self.observed_at > fresh_s:
            return "quote_stale"
        return None


@dataclass(frozen=True)
class Snapshot:
    market_ticker: str
    open_t: float
    close_t: float
    decision_t: float
    up: SideQuote | None = None
    down: SideQuote | None = None

    def validate(self):
        times = self.open_t, self.close_t, self.decision_t
        if (not token(self.market_ticker) or not all(map(finite, times))
                or self.open_t <= 0 or self.close_t - self.open_t != 900
                or not self.open_t <= self.decision_t < self.close_t):
            raise ValueError("ineligible 15-minute market metadata")
        if any(quote is not None and not isinstance(quote, SideQuote) for quote in (self.up, self.down)):
            raise ValueError("quotes must use SideQuote")


@dataclass(frozen=True)
class Scope:
    outcome_id: str
    horizon_s: int
    target_mode: str
    target: float

    def validate(self):
        targets = {"bid_at_least": ABSOLUTE_BIDS, "gross_increment": GROSS_INCREMENTS,
                   "net_increment": NET_INCREMENTS}
        if (not token(self.outcome_id) or type(self.horizon_s) is not int or self.horizon_s not in HORIZONS
                or not finite(self.target) or self.target not in targets.get(self.target_mode, ())):
            raise ValueError("unsupported registered target scope")

    def absolute_bid(self, ask):
        if self.target_mode == "gross_increment":
            return round(ask + self.target, 6)
        if self.target_mode == "bid_at_least":
            return self.target
        return None


@dataclass(frozen=True)
class ArtifactSpec:
    model_id: str
    model_digest: str
    protocol_sha256: str
    scope: Scope
    calibrated: bool
    threshold: float
    fresh_s: float = 5.0

    def validate(self):
        self.scope.validate()
        if (not token(self.model_id) or not token(self.model_digest, SHA)
                or not token(self.protocol_sha256, SHA) or type(self.calibrated) is not bool
                or not finite(self.threshold) or not .5 < self.threshold < 1
                or not finite(self.fresh_s) or not 0 < self.fresh_s <= 10):
            raise ValueError("malformed artifact or forecast policy")


@dataclass(frozen=True)
class Forecast:
    market_ticker: str
    side: str
    decision_t: float
    model_digest: str
    scope: Scope
    probability: float
    input_receipts: tuple[float, ...]
    future_bid: float | None = None
    estimated_seconds: float | None = None
    expected_net: float | None = None

    def refusal(self, snapshot, side, spec, max_age):
        if (self.market_ticker, self.side, self.decision_t, self.model_digest, self.scope) != (
                snapshot.market_ticker, side, snapshot.decision_t, spec.model_digest, spec.scope):
            return "forecast_identity_mismatch"
        if not self.input_receipts or any(not finite(t) or not 0 < t <= self.decision_t
                                          for t in self.input_receipts):
            return "forecast_input_clock_invalid"
        if self.decision_t - min(self.input_receipts) > max_age:
            return "forecast_input_stale"
        if (not finite(self.probability) or not 0 <= self.probability <= 1
                or (self.future_bid is not None and not price(self.future_bid))
                or (self.estimated_seconds is not None
                    and (not finite(self.estimated_seconds) or not 0 < self.estimated_seconds <= spec.scope.horizon_s))
                or (self.expected_net is not None and (not finite(self.expected_net) or not -2 < self.expected_net < 1))):
            return "forecast_value_invalid"
        return None


@dataclass(frozen=True)
class ScanRecord:
    prediction_id: str
    market_ticker: str
    side: str
    decision_t: float
    emitted_at: float
    close_t: float
    quote: SideQuote | None
    model_id: str
    model_digest: str
    protocol_sha256: str
    outcome_id: str
    horizon_s: int
    target_mode: str
    target: float
    target_bid: float | None
    call: str
    abstention_reason: str | None
    probability: float | None = None
    future_bid: float | None = None
    estimated_seconds: float | None = None
    expected_net: float | None = None
    research_only: bool = True
    alert: bool = False
    order: bool = False

    def ledger_fields(self):
        """Explicit input mapping for an independently managed outcome ledger."""
        return {**asdict(self), "market": self.market_ticker, "entry_ask": self.quote.ask if self.quote else None}


def read_artifact_specs(path, expected_sha256):
    """Read the pinned JSON roster, with neither executable loading nor trusted declarations from the feed."""
    with Path(path).open("rb") as stream:
        payload = stream.read(256_001)
    if len(payload) > 256_000 or hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("unverified roster")
    data = json.loads(payload)
    if data.get("schema") != "road90-shadow-roster/1":
        raise ValueError("unknown roster")
    specs = tuple(ArtifactSpec(**{**item, "scope": Scope(**item["scope"])}) for item in data["artifacts"])
    for spec in specs:
        spec.validate()
    return specs


def _record(snapshot, emitted_at, side, quote, spec, forecast, reason):
    scope = spec.scope
    ident = digest([snapshot.market_ticker, side, snapshot.decision_t, spec.model_id, spec.model_digest,
                    spec.protocol_sha256, asdict(scope)])
    call = "abstain"
    if reason is None:
        if forecast.probability >= spec.threshold:
            call = "positive"
        elif forecast.probability <= 1 - spec.threshold:
            call = "negative"
        else:
            reason = "probability_uncertain"
    return ScanRecord(
        ident, snapshot.market_ticker, side, snapshot.decision_t, emitted_at, snapshot.close_t, quote,
        spec.model_id, spec.model_digest, spec.protocol_sha256, scope.outcome_id, scope.horizon_s, scope.target_mode,
        scope.target, scope.absolute_bid(quote.ask) if quote else None, call, reason,
        forecast.probability if forecast else None, forecast.future_bid if forecast else None,
        forecast.estimated_seconds if forecast else None, forecast.expected_net if forecast else None,
    )


class Scanner:
    """Replay or stream bounded batches with one durable cursor per database.

    Use an exclusive local database for the research protocol. Every accepted tick, its records,
    and the cursor commit together. Inference is a deterministic injected callable. It receives
    (snapshot, side, spec) and returns Forecast or None. No caller code runs for ineligible quotes.
    For a live shadow callback, pass an emission clock callable. A numeric emission time is for replay.
    """

    def __init__(self, database, specs, *, max_quote_age_s=5.0):
        self.database = Path(database)
        self.specs = tuple(specs)
        if not 0 < len(self.specs) <= 128 or not finite(max_quote_age_s) or not 0 < max_quote_age_s <= 10:
            raise ValueError("invalid scanner limits")
        self.max_quote_age_s = max_quote_age_s
        for spec in self.specs:
            spec.validate()
        keys = {(spec.model_id, spec.scope) for spec in self.specs}
        if len(keys) != len(self.specs):
            raise ValueError("duplicate artifact scope")
        config = digest([self.max_quote_age_s, sorted((asdict(a) for a in self.specs), key=encode)])
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS scanner_state (
                  singleton INTEGER PRIMARY KEY CHECK(singleton = 1), config TEXT NOT NULL,
                  market TEXT, opening REAL, closing REAL, last_tick REAL, up REAL, down REAL
                );
                CREATE TABLE IF NOT EXISTS predictions (
                  id TEXT PRIMARY KEY, decision REAL NOT NULL, record TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS scanner_no_update BEFORE UPDATE ON predictions
                  BEGIN SELECT RAISE(ABORT, 'immutable forecasts'); END;
                CREATE TRIGGER IF NOT EXISTS scanner_no_delete BEFORE DELETE ON predictions
                  BEGIN SELECT RAISE(ABORT, 'immutable forecasts'); END;
            """)
            db.execute("INSERT OR IGNORE INTO scanner_state(singleton, config) VALUES (1, ?)", (config,))
            if db.execute("SELECT config FROM scanner_state WHERE singleton = 1").fetchone()[0] != config:
                raise ValueError("scanner configuration mismatch")

    def ingest(self, snapshot, forecaster, *, emitted_at):
        snapshot.validate()
        if not callable(emitted_at) and (not finite(emitted_at)
                or not snapshot.decision_t <= emitted_at < snapshot.close_t):
            raise ValueError("invalid forecast emission time")
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            market, opening, closing_t, last_tick, up, down = db.execute(
                "SELECT market, opening, closing, last_tick, up, down FROM scanner_state WHERE singleton = 1"
            ).fetchone()
            same = market == snapshot.market_ticker
            if same and (opening, closing_t) != (snapshot.open_t, snapshot.close_t):
                raise ValueError("market metadata changed")
            if not same and closing_t is not None and snapshot.open_t < closing_t:
                raise ValueError("overlapping market or late rollover input")
            if same and snapshot.decision_t < last_tick:
                raise ValueError("out-of-order decision time")
            if same and snapshot.decision_t == last_tick:
                return []
            decisions, newest = [], []
            for side, quote, previous in zip(SIDES, (snapshot.up, snapshot.down), (up, down)):
                if not same:
                    previous = None
                reason = "quote_missing" if quote is None else quote.refusal(snapshot.decision_t, self.max_quote_age_s)
                accepted_quote = None if reason else quote
                if accepted_quote is not None and previous is not None and accepted_quote.received_at <= previous:
                    reason = "quote_not_new"
                if accepted_quote is not None and not reason and accepted_quote.ask > MAX_ASK:
                    reason = "entry_price_cap"
                newest.append(accepted_quote.received_at if accepted_quote and not reason else previous)
                for spec in self.specs:
                    refused = reason
                    forecast = None
                    if refused is None:
                        target = spec.scope.absolute_bid(accepted_quote.ask)
                        if snapshot.decision_t + spec.scope.horizon_s >= snapshot.close_t:
                            refused = "horizon_reaches_close"
                        elif target is not None and not accepted_quote.ask < target < 1:
                            refused = "no_executable_target_above_entry"
                        elif not spec.calibrated:
                            refused = "model_unvalidated"
                        else:
                            candidate = forecaster(snapshot, side, spec)
                            if not isinstance(candidate, Forecast):
                                refused = "model_unavailable"
                            else:
                                refused = candidate.refusal(snapshot, side, spec, spec.fresh_s)
                                if refused is None:
                                    forecast = candidate
                    decisions.append((side, accepted_quote, spec, forecast, refused))
            emitted = emitted_at() if callable(emitted_at) else emitted_at
            if not finite(emitted) or not snapshot.decision_t <= emitted:
                raise ValueError("invalid forecast emission clock")
            rows = []
            for side, quote, spec, forecast, refused in decisions:
                if refused is None:
                    if emitted >= snapshot.close_t:
                        refused, forecast = "market_closed_at_emission", None
                    elif emitted - quote.observed_at > self.max_quote_age_s:
                        refused, forecast = "quote_stale_at_emission", None
                rows.append(_record(snapshot, emitted, side, quote, spec, forecast, refused))
            db.executemany("INSERT INTO predictions VALUES (?, ?, ?)",
                           [(record.prediction_id, record.decision_t, encode(asdict(record))) for record in rows])
            db.execute("UPDATE scanner_state SET market=?, opening=?, closing=?, last_tick=?, up=?, down=? "
                       "WHERE singleton = 1",
                       (snapshot.market_ticker, snapshot.open_t, snapshot.close_t, snapshot.decision_t, *newest))
            return rows


def scan_batch(scanner, source, forecaster, *, limit=10_000):
    """Process a bounded iterator of (Snapshot, emitted_at) items, checkpointing each accepted tick."""
    from itertools import islice

    if type(limit) is not int or not 1 <= limit <= 10_000:
        raise ValueError("scanner batch limit must be 1–10000")
    for snapshot, emitted_at in islice(source, limit):
        yield from scanner.ingest(snapshot, forecaster, emitted_at=emitted_at)
