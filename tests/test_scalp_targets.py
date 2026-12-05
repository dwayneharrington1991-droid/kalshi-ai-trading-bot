"""Live BUY/SELL scalps with model-produced targets: same-side SELL, target / window exits, withheld reasons,
no SELL for an undelivered BUY, one open scalp per side, independent opportunities, policy-valid texts."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scalp_targets as st  # noqa: E402
import smart_scalp_service as ss  # noqa: E402
import telegram_policy as tp  # noqa: E402

OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-T", "opens": OPEN, "closes": OPEN + 900}
MODEL = {"left_bands": [[315, 450], [450, 600], [600, 900]], "table": {"60|0": {"offset_c": 20}, "30|0": {"offset_c": 25}}}


def row(ua=.62, ub=.60, da=.40, db=.38, size=10):
    return {"ua": ua, "uas": size, "ub": ub, "ubs": size, "da": da, "das": size, "db": db, "dbs": size}


def make(tmp_path, delivered=None):
    sent = []
    led = ss.Ledger(tmp_path / "l.sqlite3")
    s = st.TargetScalper(led, notify=lambda ts, kind, key, text, **kw: sent.append((kind, key, text)) or True,
                         delivered=delivered, model=MODEL)
    return s, sent


def test_frozen_table_is_pinned_and_targets_are_from_the_table():
    m = st.load_table(ROOT / "research_artifacts/hznp/target_table_v1.json")
    assert m is not None and m["version"] == "target-table-v1"
    assert st.target_for(MODEL, 0.62, 400) == 0.82 and st.target_for(MODEL, 0.62, 700) is None    # band not in table
    assert st.target_for(MODEL, 0.50, 400) is None                                                 # no target -> none


def test_buy_then_same_side_sell_on_target_and_texts_pass_the_policy(tmp_path):
    s, sent = make(tmp_path)
    t0 = OPEN + 500                                                 # 400 s left -> band 0
    s.step(t0, MKT, row(), True)
    assert [k for k, _, _ in sent] == ["PRED_BUY"]
    buy = sent[0][2]
    assert buy.splitlines()[1:] == ["🟢 BUY UP @ 62%", "SELL UP @ 82% — NEXT 2–5 MIN"] and tp.check("PRED_BUY", buy)[0]
    s.step(t0 + 1, MKT, row(ub=.70), True)                          # below target: hold
    s.step(t0 + 2, MKT, row(ub=.83), True)                          # target reached (same side UP)
    kinds = [k for k, _, _ in sent]
    assert kinds[-1] == "PRED_SELL"
    sell = sent[-1][2]
    assert sell.splitlines()[1:] == ["SELL UP @ 83%", "TARGET REACHED"] and tp.check("PRED_SELL", sell)[0]


def test_down_side_and_window_end_and_independent_opportunities(tmp_path):
    s, sent = make(tmp_path)
    t0 = OPEN + 500
    s.step(t0, MKT, row(ua=.70, da=.30, db=.28), True)              # only DOWN @ 30 has a target
    assert sent[0][2].splitlines()[1:] == ["🔴 BUY DOWN @ 30%", "SELL DOWN @ 55% — NEXT 2–5 MIN"]
    s.step(t0 + 1, MKT, row(ua=.70, da=.30, db=.28), True)          # same side open -> no duplicate
    assert [k for k, _, _ in sent].count("PRED_BUY") == 1 and s.withheld.get("scalp_open")
    s.step(MKT["closes"] - 9, MKT, row(ua=.70, da=.30, db=.29), True)   # close guard -> window ended
    assert sent[-1][2].splitlines()[1:] == ["SELL DOWN @ 29%", "WINDOW ENDED"]
    assert "DOWN" not in s.open


def test_one_open_scalp_per_market_never_both_sides_and_immediate_next_opportunity(tmp_path):
    s, sent = make(tmp_path)
    t0 = OPEN + 500
    s.step(t0, MKT, row(), True)                                    # BUY UP @ 62
    s.step(t0 + 5, MKT, row(ua=.70, da=.30, db=.28), True)          # DOWN @ 30 qualifies but a scalp is open
    assert [k for k, _, _ in sent] == ["PRED_BUY"] and s.withheld["scalp_open"] >= 1
    s.step(t0 + 6, MKT, row(ua=.70, ub=.83, da=.30, db=.28), True)  # UP target reached -> SELL UP
    s.step(t0 + 7, MKT, row(ua=.70, da=.30, db=.28), True)          # next second: independent DOWN opportunity
    assert [k for k, _, _ in sent] == ["PRED_BUY", "PRED_SELL", "PRED_BUY"]
    assert "SELL UP @" in sent[1][2] and "🔴 BUY DOWN @ 30%" in sent[2][2]


def test_withheld_reasons_and_stale_quotes(tmp_path):
    s, sent = make(tmp_path)
    s.step(OPEN + 500, MKT, row(ua=.50, da=.52), True)              # no table target on either side
    s.step(OPEN + 501, MKT, row(), False)                           # stale
    s.step(OPEN + 700, MKT, row(), True)                            # 200 s left -> too late
    s.step(OPEN + 500, MKT, row(size=0), True)                      # no size
    assert sent == []
    assert {"no_target", "stale_quote", "too_late", "no_liquidity"} <= set(s.withheld)


def test_no_sell_for_a_buy_that_was_not_delivered_and_restart_restores(tmp_path):
    s, sent = make(tmp_path, delivered=lambda key: False)
    s.step(OPEN + 500, MKT, row(), True)
    s.step(OPEN + 501, MKT, row(ub=.90), True)
    assert [k for k, _, _ in sent] == ["PRED_BUY"]                  # exit recorded, SELL not sent
    s2, _ = make(tmp_path)
    s2.ledger = s.ledger
    s.step(OPEN + 503, MKT, row(), True)                            # independent new opportunity
    s2.restore()
    assert "UP" in s2.open and s2.open["UP"]["target"] == 0.82
