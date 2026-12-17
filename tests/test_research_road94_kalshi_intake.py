import pytest

from research_road94_kalshi_intake import validate_market
from tests.test_research_road90_official_settlement import OPEN, CLOSE, iso, packet

MODEL = "1" * 64


def fixture():
    evidence = packet()
    identity = evidence["market_metadata"]["ticker"]
    evidence["fees"] = {"ticker": identity, "schedule_sha256": "2" * 64, "multiplier": 1.,
                        "effective_from": OPEN, "effective_until": CLOSE}
    evidence["predictions"] = [
        {"ticker": identity, "model": "book", "sha256": MODEL, "side": "UP", "target": "FUTURE_EXECUTABLE_BID_PATH",
         "decision_at": OPEN + 50, "locked_at": OPEN + 50.5, "input_cutoff": OPEN + 50, "horizon": 120}
    ]
    market = {"ticker": identity, "opens_at": iso(OPEN), "closes_at": iso(CLOSE), "fee_multiplier": 1.,
              "rows": [{"t": 3., "event_t": 2., "receipt_t": 2.5, "quote_age": .5,
                        "ub": .40, "ua": .41, "ubs": 2., "uas": 2.,
                        "db": .58, "da": .60, "dbs": 2., "das": 2.}]}
    return market, evidence


def test_accepts_only_matched_receipt_clock_and_model_binding():
    market, evidence = fixture()
    assert validate_market(market, evidence, {"book": MODEL}, CLOSE + 60)["bound_predictions"] == 1
    market["rows"][0]["receipt_t"] = 3.1
    with pytest.raises(ValueError, match="quote clocks"):
        validate_market(market, evidence, {"book": MODEL}, CLOSE + 60)


def test_settlement_conflict_and_duplicate_prediction_are_rejected():
    market, evidence = fixture()
    evidence["official_outcome"]["result"] = "no"
    with pytest.raises(ValueError, match="contradicts"):
        validate_market(market, evidence, {"book": MODEL}, CLOSE + 60)
    market, evidence = fixture()
    evidence["predictions"] *= 2
    with pytest.raises(ValueError, match="duplicate"):
        validate_market(market, evidence, {"book": MODEL}, CLOSE + 60)
