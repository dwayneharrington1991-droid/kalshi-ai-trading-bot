"""Independent raw execution feature checks for a future development study."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from research_trade_windows import VENUES, build_trade_family  # noqa: E402

OPENING = datetime(2026, 11, 29, 18, tzinfo=timezone.utc)


def _trade(cutoff, ident, event, receipt, side, btc):
    return {"trade_id": ident, "event_at": (cutoff + timedelta(seconds=event)).isoformat(),
            "received_at": (cutoff + timedelta(seconds=receipt)).isoformat(),
            "aggressor": side, "btc": btc, "price": "60000"}


def _capture(cutoff):
    return {venue: {"product": product, "continuous_coverage": True,
                    "coverage_started_at": (cutoff - timedelta(seconds=300)).isoformat(),
                    "coverage_through_at": cutoff.isoformat(), "coverage_verified_at": cutoff.isoformat(),
                    "trades": [_trade(cutoff, "1", -.5, 0, "buy", ".6"),
                               _trade(cutoff, "1", -.5, 0, "buy", ".6"),
                               _trade(cutoff, "2", -60, -59, "sell", "1.4"),
                               _trade(cutoff, "3", -.2, .2, "sell", "100")]}
            for venue, product in VENUES.items()}


@pytest.mark.parametrize(("target", "offset"), [("first6", 0), ("opening_final", 0), ("minute6_final", 367)])
def test_each_target_uses_only_cutoff_eligible_executions(target, offset):
    cutoff = OPENING + timedelta(seconds=offset)
    captures = _capture(cutoff)
    # A different venue's fresh execution cannot hide a stale exchange timestamp.
    captures["kraken"]["trades"][0:2] = [_trade(cutoff, "1", -8, -7, "buy", ".6")]
    result = build_trade_family(target, OPENING, cutoff, captures)
    assert result["values"]["coinbase_buy_1s"] == .6
    assert result["values"]["coinbase_sell_300s"] == 1.4
    assert result["values"]["coinbase_large_net_300s"] == -1.4
    assert result["values"]["coinbase_cvd_acceleration_60s"] == 2
    assert result["values"]["agree_net_15s"] == 1
    assert result["event_at"] == (cutoff - timedelta(seconds=8)).isoformat()


def test_missing_venue_coverage_or_conflicting_execution_is_rejected():
    captures = _capture(OPENING)
    captures["kraken"]["coverage_verified_at"] = (OPENING + timedelta(seconds=1)).isoformat()
    assert build_trade_family("first6", OPENING, OPENING, captures) is None
    captures = _capture(OPENING)
    captures["kraken"]["trades"][1]["price"] = "61000"
    with pytest.raises(ValueError, match="conflicting duplicate"):
        build_trade_family("first6", OPENING, OPENING, captures)


@pytest.mark.parametrize(("target", "offset"), [("first6", 1), ("opening_final", 1), ("minute6_final", 368)])
def test_late_decision_is_rejected(target, offset):
    cutoff = OPENING + timedelta(seconds=offset)
    with pytest.raises(ValueError, match="outside target cutoff"):
        build_trade_family(target, OPENING, cutoff, _capture(cutoff))
