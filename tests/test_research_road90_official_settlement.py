from copy import deepcopy
from datetime import datetime, timezone

import numpy as np
import pytest

from research_road90_official_settlement import INDEX, probability
from research_road90_threshold_proxy import make_rows
from src.signals_display.contract_rules import snapshot

OPEN=1_800_000_000
CLOSE=OPEN+900
AT=CLOSE-30


def iso(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()


def reference(t, value):
    return {"index":INDEX,"event_t":t,"receipt_t":t,"price":value}


def packet(operator="greater", value="101", result="yes"):
    market={"ticker":"KXBTC15M-EXAMPLE","series_ticker":"KXBTC15M","strike_type":operator,
            "floor_strike":"100","open_time":iso(OPEN),"close_time":iso(CLOSE),"rules_primary":"Fixture arithmetic mean",
            "settlement_spec":{"method":"arithmetic_mean","window_seconds":60,"observation_interval_seconds":1}}
    series={"ticker":"KXBTC15M","settlement_sources":[{"name":"CF Benchmarks"}]}
    fingerprint=snapshot(market,series,received_at=iso(OPEN)).rule_fingerprint
    return {"market_metadata":market,"series_metadata":series,
            "rule_received_at":iso(OPEN),"rule_fingerprint":fingerprint,"decision_at":AT,
            "official_outcome":{"ticker":market["ticker"],"rule_fingerprint":fingerprint,"source":"KALSHI_MARKET_FINAL",
                                "expiration_value":value,"result":result,"received_at":CLOSE+1},
            "reference":reference(AT,101),"volatility":[reference(t,101) for t in range(AT-30,AT+1)],
            "known_average":[reference(t,101) for t in range(CLOSE-60,AT+1)]}


def score(row):
    return probability(row,(OPEN,CLOSE),CLOSE+60,{},1)


def test_probability_checks_official_result_and_exact_market_target():
    assert score(packet())[3]["independent_average_scenario"]==1
    low=packet("less",value="101",result="no")
    assert score(low)[3]["independent_average_scenario"]==0
    tie=packet("less_or_equal",value="100",result="yes")
    assert score(tie)[2]
    with pytest.raises(ValueError,match="disagrees"):
        score(packet("less",value="100",result="yes"))


def test_reject_late_index_and_postdecision_quotes():
    row=packet()
    row["known_average"][0]["receipt_t"]=AT+1
    with pytest.raises(ValueError,match="late"):
        score(row)
    row=packet()
    row["quote"]={"ticker":"KXBTC15M-EXAMPLE","yes_bid":.4,"yes_ask":.5,
                  "observed":AT,"receipt":AT+1}
    with pytest.raises(ValueError,match="quote"):
        score(row)


def test_incomplete_already_observed_average_is_unavailable():
    row=packet()
    row["known_average"].pop(1)
    result=score(row)
    assert result[3]=={} and "INCOMPLETE" in result[4]
    row=deepcopy(row)
    row["volatility"][1]["index"]="coinbase"
    with pytest.raises(ValueError,match="official index"):
        score(row)


def test_final_minute_proxy_cannot_read_future_close_in_its_features():
    times=np.arange(90,dtype=float)
    prices=1000.+times
    candles=np.column_stack((prices,prices,np.ones(len(prices))))
    reference_values=make_rows((candles,0),14)
    candles[44:,1]*=2
    changed=make_rows((candles,0),14)
    np.testing.assert_array_equal(reference_values[0,:-1],changed[0,:-1])
    assert changed[0,-1]!=reference_values[0,-1]
