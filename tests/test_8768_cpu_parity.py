"""Exact-output parity for the 2026-12-06 8768 CPU repairs (profile-driven memoization)."""
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from src.signals_display import multi_asset, opening_models
from src.signals_display.multi_asset import ALIASES


def _legacy_asset_from_text(text):
    matches = [
        asset for asset, words in ALIASES.items()
        if any(
            re.search(r"\b" + re.escape(word) + r"\b", text)
            or re.search(r"\bKX" + re.escape(word) + r"15M(?:\b|-)", text)
            for word in words
        )
    ]
    return matches[0] if len(matches) == 1 else None


def test_asset_patterns_match_legacy_on_fuzzed_text():
    rng = random.Random(7)
    words = [w for ws in ALIASES.values() for w in ws] + ["KX", "15M", "-", " ", "X", "ETHE", "SOLAR", "GOLDEN", "BTCX"]
    samples = ["KXBTC15M-26DEC061830-30", "KXETH15M-X", "BITCOIN PRICE", "ETHEREUM VS BTC", "XAUUSD", "KXDOGE15MX",
               "", "SILVER/GOLD", "KXSOLANA15M-1", "THE ETHER", "KXXRP15M"]
    for _ in range(4000):
        samples.append("".join(rng.choice(words) + rng.choice(["", " ", "-", "_", "/"]) for _ in range(rng.randint(1, 6))))
    for text in samples:
        assert multi_asset._asset_from_text(text) == _legacy_asset_from_text(text), text


def _journal(tmp_path):
    db = sqlite3.connect(tmp_path / "j.sqlite3")
    db.execute("CREATE TABLE forecast_outcomes (ticker TEXT, origin TEXT, observed_at TEXT, outcome INTEGER)")
    db.execute("CREATE TABLE btc_engine_opening (mode TEXT,ticker TEXT,generated_at TEXT,cutoff TEXT,closes_at TEXT,"
               "up REAL,status TEXT,payload TEXT,PRIMARY KEY(mode,ticker))")
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rng = random.Random(3)
    for i in range(160):
        opened = base + timedelta(minutes=15 * i)
        closes = opened + timedelta(minutes=15)
        ticker = f"KXBTC15M-T{i:03d}"
        observed = closes + timedelta(seconds=rng.choice([30, 90, 400]))
        up = rng.random()
        frozen = {"version": opening_models.FEATURE_VERSION, "cutoff": opened.isoformat(),
                  "max_input_received_at": (opened - timedelta(seconds=rng.choice([1, -1]) * 2)).isoformat(),
                  "sources": {}, "values": {"distance_scaled": 0.1, "return_1m": 0.01}}
        payload = {"frozen_features": frozen, "opens_at": opened.isoformat(), "data_cutoff": opened.isoformat(),
                   "up": up, "generated_at": (opened + timedelta(seconds=1)).isoformat(), "closes_at": closes.isoformat()}
        kind = i % 7
        if kind == 1:
            payload["frozen_features"]["version"] = "old"
        elif kind == 2:
            payload = "{not json"
        elif kind == 3:
            payload["up"] = up + 0.01                                # DATABASE_PAYLOAD_MISMATCH
        elif kind == 4:
            payload = None
        db.execute("INSERT INTO forecast_outcomes VALUES (?,?,?,?)",
                   (ticker, "official", observed.isoformat(), rng.choice([0, 1, 2]) if kind == 5 else rng.choice([0, 1])))
        if kind != 6:
            raw = payload if isinstance(payload, str) or payload is None else json.dumps(payload)
            db.execute("INSERT INTO btc_engine_opening VALUES (?,?,?,?,?,?,?,?)",
                       ("PUBLIC MARKET DATA", ticker, (opened + timedelta(seconds=1)).isoformat(), opened.isoformat(),
                        closes.isoformat(), up, "RECORDED", raw))
    db.commit()
    return db, base


def _legacy_coverage(db, asof):
    from collections import deque
    counts, eligible, newest, newest_label, recent = {}, 0, None, None, deque(maxlen=20)
    for raw in opening_models._opening_rows(db, asof):
        row, reason = opening_models._assess_opening(raw, asof)
        counts[reason] = counts.get(reason, 0) + 1
        recent.append({"ticker": raw[0], "label_available_at": raw[6], "status": reason})
        if row is not None:
            eligible += 1
            newest, newest_label = row["ticker"], row["label_available_at"]
    return counts, eligible, newest, newest_label, list(recent)


def test_dataset_coverage_memo_matches_full_recomputation_across_asof(tmp_path, monkeypatch):
    monkeypatch.setattr(opening_models, "_ASSESS_MEMO", {})
    db, base = _journal(tmp_path)
    # forward in time, then back in time (research callers pass historical asof), then forward again
    for hours in (10, 20, 41, 5, 30, 41, 2, 41):
        asof = base + timedelta(hours=hours)
        new = opening_models.dataset_coverage(db, asof)
        counts, eligible, newest, label, recent = _legacy_coverage(db, asof)
        assert new["eligible_frozen_openings"] == eligible and new["newest_eligible_contract"] == newest
        assert new["newest_eligible_label_available_at"] == label
        assert new["exclusion_reasons"] == {k: v for k, v in sorted(counts.items()) if k != "ELIGIBLE"}
        assert new["recent_official_eligibility"] == recent
        assert new["official_settled_contracts"] == sum(counts.values())
    assert eligible > 0 and len(counts) >= 4 and opening_models._ASSESS_MEMO
