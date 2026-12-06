"""Owner's scalp entry-price restriction (2026-12-05): hard maximum 70c on the fresh executable ask (UP and DOWN),
66-70c only with real after-fee upside, < 20c only with validated evidence (none yet), re-validated at delivery.
SELL / exits / FIRST6 / FINAL5 are never restricted."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scalp_notify as sn  # noqa: E402
import scalp_targets as st  # noqa: E402
import smart_scalp_service as ss  # noqa: E402
import telegram_policy as tp  # noqa: E402

OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-T", "opens": OPEN, "closes": OPEN + 900}
# every 5c band has a +20c (or +2c for the 65 band) target so only the price rules decide
MODEL = {"left_bands": [[315, 900]], "table": {f"{b:02d}|0": {"offset_c": 6 if b == 65 else 20} for b in range(0, 100, 5)}}


def row(ua, da, size=10, quote_t=None):
    return {"quote_t": quote_t, "ua": ua, "uas": size, "ub": ua - .02, "ubs": size, "da": da, "das": size, "db": da - .02, "dbs": size}


def make(tmp_path):
    sent = []
    s = st.TargetScalper(ss.Ledger(tmp_path / "l.sqlite3"),
                         notify=lambda ts, kind, key, text, **kw: sent.append((kind, text)) or True, model=MODEL)
    return s, sent


def test_policy_and_formatter_refuse_any_buy_above_70(monkeypatch):
    monkeypatch.setattr(tp, "SCALP_VALIDATED_HIGH_BAND", True)   # isolate the 70c cap from the 66-70c evidence gate
    assert sn.pred_buy("UP", OPEN, 0.71, 0.90) is None and sn.pred_buy("DOWN", OPEN, 0.95, 0.99) is None
    ok = sn.pred_buy("DOWN", OPEN, 0.70, 0.85)
    assert ok and tp.check("PRED_BUY", ok) == (True, None)
    forged = ok.replace("@ 70%", "@ 71%", 1)
    assert tp.check("PRED_BUY", forged)[0] is False and "70%" in tp.check("PRED_BUY", forged)[1]
    assert tp.check("PRED_BUY", ok.replace("@ 70%", "@ 70.5%", 1))[0] is False
    # SELL and directional predictions are untouched
    assert tp.check("PRED_SELL", sn.pred_sell("UP", OPEN, 0.97, "TARGET REACHED"))[0]
    assert tp.check("PRED_FINAL5", "FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%")[0]


def test_scalper_never_buys_above_70_on_either_side_regardless_of_target(tmp_path):
    s, sent = make(tmp_path)
    s.step(OPEN + 400, MKT, row(ua=.85, da=.75), True)
    assert sent == [] and s.withheld["above_70c_hard_max"] == 2


def test_below_20_withheld_without_validated_evidence_and_66_70_need_upside(tmp_path):
    s, sent = make(tmp_path)
    s.step(OPEN + 400, MKT, row(ua=.85, da=.15), True)              # DOWN 15c: no validated low-price model
    assert sent == [] and s.withheld["below_20c_unvalidated"] == 1
    s.step(OPEN + 401, MKT, row(ua=.66, da=.80), True)              # UP 66c: +6c target -> net 2c < 3c
    assert sent == [] and s.withheld["66_70c_insufficient_upside"] == 1
    s.step(OPEN + 402, MKT, row(ua=.70, da=.80), True)              # UP 70c with +20c target -> allowed
    assert [k for k, _ in sent] == ["PRED_BUY"] and "🟢 BUY UP @ 70%" in sent[0][1]


def test_preferred_range_buy_records_its_price_band(tmp_path):
    s, sent = make(tmp_path)
    s.step(OPEN + 400, MKT, row(ua=.80, da=.40), True)
    assert "🔴 BUY DOWN @ 40%" in sent[0][1]
    d = s.ledger.db.execute("SELECT detail FROM events WHERE kind=?", (st.KIND_SIGNAL,)).fetchone()[0]
    assert json.loads(d)["price_band"] == "21-40"
    assert [st.price_band(x) for x in (.20, .21, .50, .65, .66, .70, .71)] == \
        ["1-20", "21-40", "41-50", "51-65", "66-70", "66-70", "71+"]


def _queue_buy(ob, ask, now):
    text = sn.pred_buy("UP", now, ask, 0.85)
    ob.queue(now, sn.PRED_BUY, f"TGT|BUY|{ask}", text, ticker=MKT["ticker"], market_opens=OPEN)


def _cfg():
    return dict(sn.DEFAULT_CONFIG, enabled=True, kinds=[sn.PRED_BUY], quiet_windows=[])


def test_sender_revalidates_fresh_executable_ask_immediately_before_delivery(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "SCALP_VALIDATED_HIGH_BAND", True)
    qf = tmp_path / "q.json"
    now = OPEN + 400
    check = lambda tk, side, t, **kw: sn.entry_quote_check(tk, side, t, path=qf, **kw)   # noqa: E731
    out = []
    send = lambda cred, text, **kw: out.append(text) or "1"             # noqa: E731
    ob = sn.Outbox(tmp_path / "n.sqlite3")
    # price moved to 72c after the BUY was queued at 64c -> withheld
    ss.write_entry_quote(now, MKT, row(ua=.72, da=.30, quote_t=399.5), True, path=qf)
    _queue_buy(ob, 0.64, now)
    assert sn.sender_pass(ob, _cfg(), {"x": 1}, now + .3, send=send, clock=lambda: now + .3,
                          entry_check=check)[0][1] == "ENTRY_PRICE_NOT_SENT" and out == []
    # stale quote file -> withheld; fresh 66c -> sent
    ss.write_entry_quote(now - 10, MKT, row(ua=.60, da=.30, quote_t=389.5), True, path=qf)
    _queue_buy(ob, 0.60, now)
    assert sn.sender_pass(ob, _cfg(), {"x": 1}, now, send=send, clock=lambda: now,
                          entry_check=check)[0][1] == "ENTRY_PRICE_NOT_SENT"
    ss.write_entry_quote(now, MKT, row(ua=.66, da=.30, quote_t=399.5), True, path=qf)
    _queue_buy(ob, 0.65, now)
    assert sn.sender_pass(ob, _cfg(), {"x": 1}, now, send=send, clock=lambda: now,
                          entry_check=check)[0][1] == "SENT" and len(out) == 1


def test_entry_quote_check_fails_closed():
    now = OPEN
    assert sn.entry_quote_check(MKT["ticker"], "UP", now, path=Path("/nonexistent/q.json"))[0] is False
    assert sn.entry_quote_check(MKT["ticker"], None, now)[0] is False


def test_rewritten_quote_file_cannot_make_a_stale_exchange_quote_fresh(tmp_path):
    qf, now = tmp_path / "q.json", OPEN + 400
    # file written NOW (fresh flag set) but the exchange quote itself is 25 s old -> withheld
    ss.write_entry_quote(now, MKT, row(ua=.60, da=.40, quote_t=375.0), True, path=qf)
    ok, why = sn.entry_quote_check(MKT["ticker"], "UP", now, path=qf)
    assert ok is False and "exchange quote stale" in why
    ss.write_entry_quote(now, MKT, row(ua=.60, da=.40, quote_t=None), True, path=qf)
    assert sn.entry_quote_check(MKT["ticker"], "UP", now, path=qf)[0] is False
    ss.write_entry_quote(now, MKT, row(ua=.60, da=.40, quote_t=398.0), True, path=qf)
    assert sn.entry_quote_check(MKT["ticker"], "UP", now, path=qf) == (True, None)


def test_buy_withheld_when_entry_moved_above_advert_or_target_no_longer_clears_fees(tmp_path):
    qf, now = tmp_path / "q.json", OPEN + 400
    ss.write_entry_quote(now, MKT, row(ua=.63, da=.40, quote_t=399.0), True, path=qf)
    chk = lambda text: sn.entry_quote_check(MKT["ticker"], "UP", now, path=qf, text=text)   # noqa: E731
    assert chk(sn.pred_buy("UP", now, .60, .85))[0] is False          # 63c now vs advertised 60c
    assert chk(sn.pred_buy("UP", now, .62, .85)) == (True, None)      # within 1c display rounding
    assert chk(sn.pred_buy("UP", now, .63, .65))[0] is False          # 2c gross minus fees < 1c net
    assert chk("BUY SIGNAL\ngarbled")[0] is False
    # SELL / FINAL5 / FIRST6 are never price-checked: only PRED_BUY reaches entry_check


def test_delivery_reapplies_high_price_minimum_upside_after_one_cent_move(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "SCALP_VALIDATED_HIGH_BAND", True)
    qf, now = tmp_path / "q.json", OPEN + 400
    # 65c was allowed when advertised; a fresh 66c ask is within display tolerance,
    # but a 72c target now nets only 2c after fees, below the 66-70c 3c requirement.
    ss.write_entry_quote(now, MKT, row(ua=.66, da=.40, quote_t=399.0), True, path=qf)
    ok, reason = sn.entry_quote_check(
        MKT["ticker"], "UP", now, path=qf, text=sn.pred_buy("UP", now, .65, .72))
    assert ok is False and "upside" in reason


def test_delivery_rejects_price_move_into_unvalidated_sub_20c_band(tmp_path):
    qf, now = tmp_path / "q.json", OPEN + 400
    ss.write_entry_quote(now, MKT, row(ua=.19, da=.40, quote_t=399.0), True, path=qf)
    ok, reason = sn.entry_quote_check(
        MKT["ticker"], "UP", now, path=qf, text=sn.pred_buy("UP", now, .20, .40))
    assert ok is False and "below 20c" in reason


def test_66_70c_buys_are_not_delivered_without_validated_expectancy(tmp_path):
    # owner 2026-12-05: a theoretical target net is not enough; no candidate has validated 66-70c expectancy
    assert tp.SCALP_VALIDATED_HIGH_BAND is False and tp.SCALP_VALIDATED_BELOW_MIN is False
    text = sn.pred_buy("UP", OPEN, .68, .95)                         # 27c gross target: theoretically profitable
    assert tp.check("PRED_BUY", text)[0] is False
    assert tp.check("PRED_BUY", sn.pred_buy("UP", OPEN, .65, .90)) == (True, None)
    assert tp.check("PRED_BUY", sn.pred_buy("UP", OPEN, .19, .40))[0] is False
    qf, now = tmp_path / "q.json", OPEN + 400
    ss.write_entry_quote(now, MKT, row(ua=.66, da=.40, quote_t=399.0), True, path=qf)
    ok, why = sn.entry_quote_check(MKT["ticker"], "UP", now, path=qf, text=sn.pred_buy("UP", now, .65, .90))
    assert ok is False and "validated" in why
