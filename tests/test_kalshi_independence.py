"""Live prediction lines must not take Kalshi contract prices as inputs (the strike/timing define the target only)."""
import inspect
import re

from src.signals_display import features, first6, minute6, consensus, learning

PRICE = re.compile(r"(kalshi|yes_|no_ask|no_bid|up_ask|up_bid|down_ask|down_bid|implied|odds|market_mid|contract_price)", re.I)


def test_ai1_ai2_candidate_feature_set_has_no_kalshi_price_inputs():
    assert not [n for n in features.FEATURES if PRICE.search(n)]


def test_model_reads_inputs_by_fixed_names_so_injected_kalshi_prices_cannot_move_it():
    prep = {"names": ["return_1m", "distance_scaled"], "means": [0, 0], "scales": [1, 1]}
    base = {"return_1m": 0.3, "distance_scaled": -0.2}
    injected = dict(base, up_ask=0.99, kalshi_implied_up=0.99, market_mid=0.99)
    assert learning.transform(base, prep) == learning.transform(injected, prep)


def test_first6_minute6_and_combined_signatures_take_no_market_prices():
    assert list(inspect.signature(first6.predict).parameters) == ["closes"]
    assert list(inspect.signature(minute6.component_a).parameters)[:2] == ["closes", "threshold"]
    assert list(inspect.signature(minute6.component_b).parameters) == ["closes"]
    assert list(inspect.signature(minute6.component_c).parameters) == ["engine_up"]
    assert list(inspect.signature(minute6.consensus).parameters) == ["a", "b", "c"]
    params = list(inspect.signature(consensus.combine).parameters)
    assert not [p for p in params if PRICE.search(p)]
