"""Continuous shadow opportunity scanner (frozen XEX-TOX): pinned model, multiple independent opportunities per
market, cooldown/caps, horizon exits after fees, scanning resumes after exits, stale data blocks signals."""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scalp_opportunity as so  # noqa: E402
import smart_scalp_service as ss  # noqa: E402

MODEL = ROOT / "research_artifacts" / "hznp" / "xex_tox_model.json"
OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-TEST", "opens": OPEN, "closes": OPEN + 900}


def intel(one_sided, status="LIVE"):
    win = lambda v, w: {"one_sided": v, "covered_s": w}
    venue = {"status": status, "executed": {"60s": win(one_sided, 60), "300s": win(one_sided, 300)}}
    return {"status": "LIVE" if status == "LIVE" else "STALE", "venues": {"coinbase": venue, "kraken": dict(venue)}}


def row(ub, size=50):
    return {"ub": ub, "ua": round(ub + .02, 2), "ubs": size, "uas": size, "db": round(.98 - ub, 2),
            "da": round(1 - ub, 2), "dbs": size, "das": size}


def scanner(tmp_path):
    return so.ToxScanner(ss.Ledger(tmp_path / "l.sqlite3"), so.load_model(MODEL))


def kinds(sc_, kind):
    return sc_.ledger.db.execute("SELECT side, price, net FROM events WHERE kind=? ORDER BY id", (kind,)).fetchall()


def test_model_is_pinned_and_tampering_is_refused(tmp_path):
    assert so.load_model(MODEL)["features"] == ["cb_vpin300", "kr_vpin300", "cb_vpin60", "kr_vpin60"]
    bad = tmp_path / "m.json"
    shutil.copy(MODEL, bad)
    bad.write_text(bad.read_text().replace('"horizon_s": 300', '"horizon_s": 301'))
    assert so.load_model(bad) is None


def test_scans_whole_market_takes_multiple_opportunities_and_resumes_after_exits(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    for k in range(0, 560, 2):                                  # strong Kraken/Coinbase buying the whole time
        s.step(OPEN + k, MKT, row(.40), True, intel(.9))
    sig = kinds(s, "SHADOW_TOX_SIGNAL")
    assert sig and all(side == "UP" for side, _, _ in sig)       # DOWN never qualifies on buy-side pressure
    ts = [r[0] for r in s.ledger.db.execute("SELECT ts FROM events WHERE kind='SHADOW_TOX_SIGNAL' ORDER BY ts")]
    assert all(b - a >= so.COOLDOWN_S for a, b in zip(ts, ts[1:]))   # cooldown, never duplicated
    exits = kinds(s, "SHADOW_TOX_EXIT")
    assert exits and all(net == round(ss.sc.exit_net(.40, .42, 1.0), 4) for _, _, net in exits)   # both fees
    # entries kept being taken after earlier shadow positions closed (not one-and-done), with <= 3 open at once
    first_exit = s.ledger.db.execute("SELECT MIN(ts) FROM events WHERE kind='SHADOW_TOX_EXIT'").fetchone()[0]
    assert any(t > first_exit for t in ts) and len(s.open) <= so.MAX_OPEN
    assert max(ts) <= MKT["closes"] - so.HORIZON_S - so.DELAY_S - 10   # no entry too late for the horizon


def test_stale_data_blocks_signals_and_restart_reopens_pending_entries(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    s.step(OPEN + 100, MKT, row(.40), False, intel(.9))
    s.step(OPEN + 102, MKT, row(.40), True, intel(.9, status="RESYNC"))
    assert kinds(s, "SHADOW_TOX_SIGNAL") == [] and s.view_cache["status"] == "DATA STALE"
    s.step(OPEN + 104, MKT, row(.40), True, intel(.9))
    assert len(kinds(s, "SHADOW_TOX_SIGNAL")) == 1
    s2 = so.ToxScanner(s.ledger, so.load_model(MODEL))
    s2.restore()
    assert len(s2.open) == 1 and s2.open[0]["side"] == "UP"
    summary = s2.summary()
    assert summary["signals"] == 1 and "not validated" in summary["label"]
