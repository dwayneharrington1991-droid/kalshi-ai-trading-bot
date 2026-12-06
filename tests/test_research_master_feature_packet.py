from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_master_feature_packet as packet  # noqa: E402
from research_master_v1 import LOCAL_QUOTE_CLOCK, parse_rows  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def test_feature_packet_matches_receipt_causal_replay_and_never_invents_exchange_time(monkeypatch):
    ticker = "KXBTC15M-SYNTHETIC"
    side = "UP"
    opening, decision = 900., 990.
    rows = [{"t": 89., "quote_age": 1., "ub": .3, "ua": .31, "ubs": 2, "uas": 2}]
    context = {"ticker": ticker, "side": side, "ask": .31, "opened": opening, "decision": 90.}
    monkeypatch.setattr(packet, "opportunities", lambda *_: [(context, rows, [89.], 1., None)])
    versions = {"A": "chart2:test"}
    early = {"versions": {"chart2": versions["A"]}, "sides": {side: {"scores": {"chart2": .4},
                                                                    "engine_received_at": {"chart2": 989.}}}}
    later = {"versions": {"chart2": versions["A"]}, "sides": {side: {"scores": {"chart2": .95},
                                                                    "engine_received_at": {"chart2": 991.}}}}
    tape = [{"ticker": ticker}]
    features, counts = packet.packet(tape, {ticker: [(989., early), (991., later)]}, versions, 5)
    row, = features
    assert row["quote_local_observed_at"] == 988
    assert row["quote_at"] == 989 and "quote_event_at" not in row
    assert row["engines"]["A"]["value"] == .4 and counts["complete"] == 1
    row["label"] = {"kind": "verified_executable_bid", "value": .35, "target_at": decision + 120,
                    "known_at": decision + 130}
    export = {"schema": "master-v1-export.v1", "phase": "fit", "registry_sha256": "bound",
              "quote_clock": LOCAL_QUOTE_CLOCK, "head": "future_bid_120", "rows": features}
    plan = Registry("bound", {"fit": (900, 1800)}, 0.)
    assert not parse_rows(export, plan, "fit", "future_bid_120", versions)[0]
    assert parse_rows(export, plan, "fit", "future_bid_120", versions, quote_clock=LOCAL_QUOTE_CLOCK)[0]
    with pytest.raises(ValueError, match="non-opening"):
        parse_rows(export, plan, "fit", "first6_btc", versions, quote_clock=LOCAL_QUOTE_CLOCK)
