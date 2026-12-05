"""LIVE BITCOIN BUYING VS SELLING panel: executed volume, coverage-honest, same rule as Telegram."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "src/signals_display/dashboard.html").read_text(encoding="utf-8")


def test_panel_sits_below_the_five_lines_and_above_the_order_book_ladder():
    top = HTML[HTML.index('<section id="minimal-opening"'):]
    assert top.index('id="ai-three-lines"') < top.index('id="flow-card"') < top.index('id="orderbook-card"')
    assert "#flow-card{grid-column:1/-1;order:-1;" in HTML           # same grid order as the five lines, after them
    for text in ("LIVE BITCOIN BUYING VS SELLING", "GREEN — BTC BOUGHT", "RED — BTC SOLD", "Aggressive buys",
                 "Aggressive sells", '>1 SEC<', '>5 SEC<', '>15 SEC<', '>5 MIN<', 'data-w="60s" class="on"'):
        assert text in HTML


def _run(payload, window="60s", venue="coinbase"):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    start = HTML.index("var card = document.getElementById('flow-card')")
    block = HTML[HTML.rindex("<script>", 0, start) + 8:HTML.index("</script>", start)]
    stub = r"""
function El(){this.textContent='';this.className='';this.style={};this.offsetParent={};}
El.prototype.addEventListener=function(){}; El.prototype.querySelectorAll=function(){return [];};
var ids={}; var document={hidden:false,getElementById:function(i){return ids[i]||(ids[i]=new El());},addEventListener:function(){}};
var window={}; var setInterval=function(){};
var fetch=function(){return new Promise(function(){});};
"""
    src = stub + block + ";window.__flowPanel.setWindow(" + json.dumps(window) + ");window.__flowPanel.setVenue(" + \
        json.dumps(venue) + ");window.__flowPanel.render(" + json.dumps(payload) + ");var o={};" + \
        "['fc-buy','fc-sell','fc-buy-pct','fc-sell-pct','fc-net','fc-label','fc-venues','fc-meta'].forEach(function(k){o[k]=ids[k].textContent;});" + \
        "o.bar=ids['fc-bar-buy'].style.width;o.cls=ids['fc-label'].className;console.log(JSON.stringify(o));"
    out = subprocess.run([node, "-e", src], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _w(buy, sell, coverage="COMPLETE", trades=12, covered=60.0):
    return {"buy_btc": buy, "sell_btc": sell, "trades": trades, "coverage": coverage, "covered_s": covered}


def _snap(cb, kr, status="OK"):
    return {"status": status, "snapshot_age_s": 0.4, "venues": {
        "coinbase": {"status": "LIVE", "age_s": 0.1, "trades": cb}, "kraken": {"status": "LIVE", "age_s": 0.2, "trades": kr}}}


def test_big_numbers_percentages_net_and_pressure():
    r = _run(_snap({"60s": _w(0.715, 1.46)}, {"60s": _w(0.1, 0.1)}))
    assert r["fc-buy"] == "0.7150 BTC" and r["fc-sell"] == "1.4600 BTC"
    assert r["fc-buy-pct"] == "32.9%" and r["fc-sell-pct"] == "67.1%" and r["bar"] == "32.9%"
    assert r["fc-net"].startswith("NET −0.7450 BTC (bought minus sold) · 12 trades in the last 60 sec")
    assert r["fc-label"] == "SELL PRESSURE — sellers more aggressive" and r["cls"] == "sell"
    assert "Source: Coinbase BTC-USD" in r["fc-meta"]


def test_window_selection_uses_only_that_window():
    snap = _snap({"5s": _w(1.2, 0.8), "60s": _w(0.0, 5.0)}, {"5s": _w(0, 0), "60s": _w(0, 0)})
    r = _run(snap, window="5s")
    assert r["fc-buy"] == "1.2000 BTC" and r["fc-label"].startswith("BUY PRESSURE")   # +0.2 exactly, as in Python
    assert "last 5 sec" in r["fc-meta"]


def test_combined_view_needs_both_venues_complete_and_never_double_counts():
    r = _run(_snap({"60s": _w(1.0, 0.5)}, {"60s": _w(0.25, 0.25)}), venue="both")
    assert r["fc-buy"] == "1.2500 BTC" and r["fc-sell"] == "0.7500 BTC"
    r = _run(_snap({"60s": _w(1.0, 0.5)}, {"60s": _w(0.25, 0.25, coverage="PARTIAL", covered=20.0)}), venue="both")
    assert r["fc-buy"] == "UNAVAILABLE" and "needs both exchanges complete" in r["fc-label"]


def test_gaps_and_stale_data_show_unavailable_never_zero_but_a_verified_quiet_market_is_zero():
    r = _run(_snap({"60s": _w(0.0, 0.0, coverage="PARTIAL", covered=12.0)}, {}))
    assert r["fc-buy"] == "UNAVAILABLE" and "Coinbase (filling: 12s of 60 sec)" in r["fc-label"]
    r = _run(_snap({"60s": _w(0.3, 0.1)}, {}, status="STALE"))
    assert r["fc-buy"] == "UNAVAILABLE" and r["cls"] == "na"
    r = _run(_snap({"60s": {"buy_btc": 0.3, "sell_btc": 0.1, "trades": 3}}, {}))      # old collector: no coverage
    assert r["fc-buy"] == "UNAVAILABLE"
    r = _run(_snap({"60s": _w(0.0, 0.0, trades=0)}, {}))
    assert r["fc-buy"] == "0.0000 BTC" and r["fc-label"] == "QUIET — no trades in this window"


def test_ipad_home_screen_touch_and_safari_resume_support():
    assert 'name="apple-mobile-web-app-capable" content="yes"' in HTML and "viewport-fit=cover" in HTML
    assert "@media (pointer:coarse)" in HTML and "min-height:44px" in HTML          # touch-sized controls
    assert "@media (min-width:1101px) and (max-width:1400px){#ai-three-lines{margin-top:96px}}" in HTML
    assert "e.persisted" in HTML and "addEventListener('online'" in HTML              # resume after suspension
