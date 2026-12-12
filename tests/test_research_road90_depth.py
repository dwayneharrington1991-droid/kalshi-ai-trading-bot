"""Software tests for full-depth book features (R90-204). Synthetic books only; no predictive claim."""
from decimal import Decimal

from research_road90_book import Book
from research_road90_depth import depth_features, wall_depletion


def _book(yes, no):
    b = Book("T")
    b.apply_snapshot({"yes_dollars_fp": [[p, s] for p, s in yes], "no_dollars_fp": [[p, s] for p, s in no]}, 0.0)
    return b


def test_imbalance_and_walls_from_top_k():
    b = _book(yes=[("0.4000", "100"), ("0.3900", "300")], no=[("0.5000", "50"), ("0.5500", "200")])
    f = depth_features(b, k=10)
    assert f["depth_bid_k"] == 400.0 and f["depth_ask_k"] == 250.0
    assert abs(f["imbalance_k"] - (400 - 250) / 650) < 1e-12
    assert f["bid_wall_price"] == 0.39 and f["bid_wall_size"] == 300.0
    assert f["ask_wall_price"] == 0.45 and f["ask_wall_size"] == 200.0   # NO bid 0.55 = YES ask 0.45


def test_top_k_limits_depth():
    b = _book(yes=[("0.4000", "10"), ("0.3900", "20"), ("0.3800", "1000")], no=[("0.5000", "5")])
    assert depth_features(b, k=2)["depth_bid_k"] == 30.0


def test_invalid_or_one_sided_book_is_none_not_zero():
    b = Book("T")
    assert depth_features(b) is None
    assert depth_features(_book(yes=[("0.4000", "10")], no=[])) is None


def test_wall_depletion_bounds_and_missing():
    assert wall_depletion(None, 5) is None
    assert wall_depletion(100, 100) == 0.0
    assert wall_depletion(100, 25) == 0.75
    assert wall_depletion(100, 150) == 0.0       # growth is not depletion
    assert wall_depletion(100, 0) == 1.0


def test_exact_decimal_sizes_survive_round_trips():
    b = _book(yes=[("0.4000", "1000000.37")], no=[("0.5000", "10")])
    for _ in range(500):
        b.apply_delta({"side": "yes", "price_dollars": "0.4000", "delta_fp": "0.13"}, 1.0)
        b.apply_delta({"side": "yes", "price_dollars": "0.4000", "delta_fp": "-0.13"}, 1.0)
    assert depth_features(b, k=1)["bid_wall_size"] == float(Decimal("1000000.37"))
