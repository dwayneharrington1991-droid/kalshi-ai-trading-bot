"""OF2: extended executed-volume features, point-in-time, complete trade capture required, specs load."""
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import export_of2_records as ex2  # noqa: E402
import research_order_flow_value as rv  # noqa: E402

T0 = datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc).timestamp()
COLS = ("ts, venue, status, mid, spread, bid_025, ask_025, imb_010, imb_025, buy_1s, sell_1s, cvd, top_bid_wall, "
        "top_bid_wall_px, top_ask_wall, top_ask_wall_px, event_age, trade_cov_s, large_buy_1s, large_sell_1s")


def _db(path, seconds=400, gap_at=None, cov_missing=False):
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE book_seconds({', '.join(c + ' REAL' if c not in ('venue', 'status') else c + ' TEXT' for c in COLS.split(', '))})")
    for i in range(seconds):
        t = T0 + i
        for v, buy in (("coinbase", 0.5), ("kraken", 0.2)):
            cov = None if cov_missing else (0.0 if gap_at is not None and i == gap_at else 1.0)
            db.execute(f"INSERT INTO book_seconds ({COLS}) VALUES ({','.join('?' * 20)})",
                       (t, v, "LIVE", 60000 + i * 0.1, 0.1, 5, 4, 0.1, 0.2, buy, 0.25, i * (buy - 0.25),
                        3, 59990, 2, 60010, 0.1, cov, 1.0 if i % 100 == 0 else 0.0, 0.0))
    db.commit()


def test_flow_features_are_point_in_time_and_correct(tmp_path):
    _db(tmp_path / "f.db")
    decision = datetime.fromtimestamp(T0 + 350.5, timezone.utc)          # rows at T0+51 .. T0+350 are in the window
    fams, why = ex2.Flow(tmp_path / "f.db").families(decision)
    assert why is None and datetime.fromisoformat(fams["flow"]["received_at"]).timestamp() <= decision.timestamp()
    f = fams["flow"]["values"]
    assert f["coinbase_buy_60s"] == pytest.approx(30.0) and f["coinbase_sell_60s"] == pytest.approx(15.0)
    assert f["coinbase_net_1s"] == pytest.approx(0.25) and f["coinbase_aggr_60s"] == pytest.approx(2 / 3)
    assert f["kraken_net_60s"] == pytest.approx(-3.0) and f["agree_net_60s"] == 0.0     # opposite signs
    assert f["coinbase_cvd_change_60s"] == pytest.approx(60 * 0.25) and f["coinbase_cvd_accel_60s"] == pytest.approx(0.0)
    assert f["coinbase_large_net_300s"] == pytest.approx(3.0)                          # seconds 100, 200, 300
    assert f["coinbase_ret_60s_bps"] == pytest.approx(((60000 + 35.0) / (60000 + 29.0) - 1) * 1e4)
    assert f["coinbase_bid_absorb_60s"] == pytest.approx(15.0)                          # bid wall held
    assert f["coinbase_ask_consume_60s"] == pytest.approx(30.0)                         # mid 60035 is above the 60010 wall


def test_incomplete_trade_capture_excludes_the_decision(tmp_path):
    _db(tmp_path / "g.db", gap_at=200)
    fams, why = ex2.Flow(tmp_path / "g.db").families(datetime.fromtimestamp(T0 + 350.5, timezone.utc))
    assert fams is None and "trade capture incomplete" in why
    _db(tmp_path / "h.db", cov_missing=True)                              # rows from before the coverage column
    assert ex2.Flow(tmp_path / "h.db").families(datetime.fromtimestamp(T0 + 350.5, timezone.utc))[0] is None


@pytest.mark.parametrize("target", ["opening_final", "first6", "minute6_final"])
def test_specs_load_under_the_frozen_evaluator_and_nest_ai_b(target):
    path = ROOT / "research_artifacts" / "of2" / f"spec_{target}.json"
    spec = rv._load_spec(path)
    of1 = json.loads((ROOT / "research_artifacts" / "of1" / f"spec_{target}.json").read_text())
    c = json.loads(path.read_text())["candidates"]
    assert c["AI_B_walls"] == of1["candidates"]["AI_B_walls"]
    assert set(c["AI_B_walls"]) < set(c["AI_C_flow"]) < set(c["AI_C_flow_all"])
    assert spec["prospective_start"] >= ex2.START and spec["eval_start"] > spec["prospective_start"]


def test_rows_after_the_decision_cannot_change_any_feature(tmp_path):
    """Leakage guard: rewriting every collector row after the decision leaves all OF1/OF2 families unchanged."""
    _db(tmp_path / "a.db")
    decision = datetime.fromtimestamp(T0 + 350.5, timezone.utc)
    before, _ = ex2.Flow(tmp_path / "a.db").families(decision)
    db = sqlite3.connect(tmp_path / "a.db")
    db.execute("UPDATE book_seconds SET mid=99999, buy_1s=50, sell_1s=0, cvd=1e6, top_bid_wall_px=1, "
               "top_ask_wall_px=1e6 WHERE ts > ?", (decision.timestamp(),))
    db.commit()
    after, _ = ex2.Flow(tmp_path / "a.db").families(decision)
    assert after == before
