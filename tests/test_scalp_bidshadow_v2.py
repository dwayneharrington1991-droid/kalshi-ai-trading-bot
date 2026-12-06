import hashlib
import json

import pytest

from scripts import scalp_bidshadow as v1
from scripts.scalp_bidshadow_v2 import DurableBidShadow


def _artifact(tmp_path):
    buckets = {"0|0": -0.08, "1|0": -0.21, "2|0": -0.3, "3|0": -0.4, "4|0": -0.14}

    def quantile(fallback):
        return {
            "kind": "anchored_change",
            "fallback": fallback,
            "buckets": buckets,
        }

    artifact = {
        "schema": "sledgehammer.shadow.v1",
        "mode": "shadow_only",
        "delay": 5,
        "targets": {},
        "bids": {
            "120": {
                "0.1": quantile(-0.25),
                "0.5": quantile(-0.01),
                "0.9": quantile(0.18),
            }
        },
    }
    path = tmp_path / "artifact.json"
    raw = json.dumps(artifact).encode()
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _row(quote_t, up_bid=0.40, up_ask=0.42, size=5):
    return {
        "quote_t": quote_t,
        "ub": up_bid,
        "ua": up_ask,
        "ubs": size,
        "uas": size,
        "db": 1 - up_ask,
        "da": 1 - up_bid,
        "dbs": size,
        "das": size,
    }


def test_restart_restores_pending_labels_and_prevents_duplicate_slot_decisions(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-TEST", "opens": 0.0}

    first = DurableBidShadow(artifact, ledger, sha)
    first.step(30.5, market, _row(30.0), True)
    assert first.summary()["predictions"] == 2
    assert first.summary()["pending"] == 2

    restarted = DurableBidShadow(artifact, ledger, sha)
    assert len(restarted.pending) == 2
    assert restarted.last_slot == (market["ticker"], 1)
    restarted.step(31.0, market, _row(30.8), True)
    assert restarted.summary()["predictions"] == 2

    restarted.step(36.5, market, _row(36.0), True)
    after_entry_restart = DurableBidShadow(artifact, ledger, sha)
    assert all(record["entry"] == 0.42 for record in after_entry_restart.pending if record["side"] == "UP")
    assert all(record["entry_t"] == 36.0 for record in after_entry_restart.pending)

    after_entry_restart.step(161.5, market, _row(161.0, up_bid=0.50, up_ask=0.52), True)
    final = DurableBidShadow(artifact, ledger, sha)
    assert final.summary()["predictions"] == 4
    assert final.summary()["pending"] == 2
    assert final.summary()["observed"] == 2


def test_restart_persists_consumed_slot_even_without_a_qualifying_quote(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-EMPTY", "opens": 0.0}
    recorder = DurableBidShadow(artifact, ledger, sha)
    recorder.step(30.5, market, _row(30.0, size=0), True)
    assert recorder.summary()["predictions"] == 0

    restarted = DurableBidShadow(artifact, ledger, sha)
    restarted.step(31.0, market, _row(31.0), True)

    assert restarted.summary()["predictions"] == 0
    assert restarted.last_slot == (market["ticker"], 1)


def test_ledger_is_artifact_pinned_and_never_uses_v1_output(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    DurableBidShadow(artifact, ledger, sha)

    changed = json.loads(artifact.read_text())
    changed["bids"]["120"]["0.1"]["fallback"] = -0.2
    other_artifact = tmp_path / "other-artifact.json"
    raw = json.dumps(changed).encode()
    other_artifact.write_bytes(raw)
    with pytest.raises(ValueError, match="different artifact"):
        DurableBidShadow(other_artifact, ledger, hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="frozen BIDSHADOW-1 output"):
        DurableBidShadow(artifact, v1.OUT_PATH, sha)
