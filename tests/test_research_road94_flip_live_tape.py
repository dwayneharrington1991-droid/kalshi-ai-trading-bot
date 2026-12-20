"""Software-correctness tests: the live quote adapter feeds PR #49's own price() and feature code (90286). Synthetic books."""
from decimal import Decimal

import research_road90_book as BK
import research_road94_flip_live_tape as LT
from research_scalp_execution_audit import price
from research_road90_reversal_events import continuous_points
from research_road94_flip_intelligence import causal_features

OPEN = 1797700000.0


def _book(yes, no):
    b = BK.Book("KX")
    b.yes = {round(p, 4): Decimal(s) for p, s in yes}
    b.no = {round(p, 4): Decimal(s) for p, s in no}
    b.valid = True
    return b


def test_row_fields_and_both_sides_are_mapped():
    b = _book([(0.40, "10"), (0.41, "5")], [(0.57, "7"), (0.55, "3")])
    r = LT.quote_row(b, OPEN, OPEN + 100.0)
    assert r["t"] == 100.0
    assert r["ub"] == 0.41 and r["ubs"] == 5.0            # YES bid = max YES, size there
    assert r["ua"] == round(1 - 0.57, 4) and r["uas"] == 7.0   # YES ask = 1 - max NO, size of that NO level
    assert r["db"] == 0.57 and r["dbs"] == 7.0             # NO bid = max NO
    assert r["da"] == round(1 - 0.41, 4) and r["das"] == 5.0   # NO ask = 1 - max YES
    assert price(r, "UP", r["t"]) == 0.41
    assert price(r, "DOWN", r["t"], entry=True) == round(1 - 0.41, 4)


def test_crossed_empty_or_out_of_window_books_yield_no_row():
    assert LT.quote_row(_book([(0.60, "1")], [(0.55, "1")]), OPEN, OPEN + 5) is None   # crossed
    assert LT.quote_row(_book([], [(0.55, "1")]), OPEN, OPEN + 5) is None
    assert LT.quote_row(_book([(0.4, "1")], [(0.5, "1")]), OPEN, OPEN + 901) is None  # after market close
    assert LT.quote_row(None, OPEN, OPEN + 5) is None


def test_continuous_points_and_causal_features_run_on_live_rows():
    rt = LT.RollingTape()
    for i in range(12):
        yes_bid = 0.40 + 0.001 * i
        b = _book([(round(yes_bid, 4), "10")], [(round(1 - 0.42, 4), "6")])
        rt.add("KX", LT.quote_row(b, OPEN, OPEN + 100.0 + i))
    tape = rt.tape("KX")
    times = [r["t"] for r in tape]
    pts = continuous_points(tape, "UP")
    assert pts and pts[-1][-1].bid == tape[-1]["ub"]
    class S: pass
    s = S(); s.t = tape[-1]["t"]; s.side = "UP"; s.ask = tape[-1]["ua"]; s.bid = tape[-1]["ub"]
    feats = causal_features(s, tape, times, s.ask + 0.02)
    assert feats is None or len(feats) == 16           # None = insufficient history, never a guess


def test_rolling_buffer_is_bounded():
    rt = LT.RollingTape(window_s=30.0)
    for i in range(1000):
        rt.add("KX", {"t": float(i), "quote_age": 0.0, "ua": .5, "uas": 1., "ub": .49, "ubs": 1., "da": .51, "das": 1., "db": .5, "dbs": 1.})
    assert len(rt.tape("KX")) <= 31


def test_features_compute_for_a_low_price_side_with_continuous_history():
    rt = LT.RollingTape()
    for i in range(16):                                  # one update per second, YES ask near 5 cents
        b = _book([(0.04 + 0.0001 * i, "10")], [(0.94, "8")])
        rt.add("KX", LT.quote_row(b, OPEN, OPEN + 100.0 + i))
    tape = rt.tape("KX")
    times = [r["t"] for r in tape]
    latest = tape[-1]
    class S: pass
    s = S(); s.t = latest["t"]; s.side = "UP"; s.ask = latest["ua"]; s.bid = latest["ub"]
    feats = causal_features(s, tape, times, s.ask)
    assert feats is not None and len(feats) == 16
