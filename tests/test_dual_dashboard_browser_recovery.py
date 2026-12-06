"""Run dashboard client code against deterministic browser and transport fixtures."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def node(source):
    executable = shutil.which("node")
    if not executable:
        pytest.skip("Node is unavailable")
    result = subprocess.run([executable, "-e", source], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_opening_refresh_recovers_after_restart_on_browser_without_native_timeout():
    html = (ROOT / "src/signals_display/dashboard.html").read_text()
    timeout = html[html.index("function dashboardTimeout("):].split("\n}", 1)[0] + "\n}"
    restart = html[html.index("function staleDashboardSnapshot("):html.index("async function refresh(){")]
    result = node("""
        global.AbortSignal = {};
        let callback, aborted=false;
        global.AbortController = class {constructor(){this.signal={fallback:true}} abort(){aborted=true}};
        global.setTimeout = (fn, ms) => {if(ms!==5000)throw Error(ms); callback=fn;};
        const lastPublishedTime=2000,lastStateTime=1900,lastServerVersion=900;
    """ + timeout + restart + """
        const signal=dashboardTimeout(5000);
        callback();
        console.log(JSON.stringify({
          fallback: signal.fallback && aborted,
          acceptsRestart: !staleDashboardSnapshot(3,3000,2950),
          rejectsLate: staleDashboardSnapshot(901,1000,999),
          rejectsDuplicate: staleDashboardSnapshot(900,2000,1900),
          watchesRestart: dashboardNoticeIsNew({state_version:3,changed:false,published_at:new Date(3000).toISOString()})
        }));
    """)
    assert result == dict(fallback=True, acceptsRestart=True, rejectsLate=True, rejectsDuplicate=True, watchesRestart=True)


@pytest.mark.parametrize("path,expected", [("/", "/api/status"), ("/scalp", "/scalp/api/status"),
                                           ("/scalp/", "/scalp/api/status")])
def test_scalp_refresh_recovers_and_clears_stale_quotes(path, expected):
    html = (ROOT / "scripts/smart_scalp_page.html").read_text()
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    script = script.replace("load();setInterval(load,2000);", "").replace("setInterval(tick,250);", "")
    result = node(f"const route={json.dumps(path)};\n" + """
        const byId={};global.document={body:{classList:{toggle(){}}},getElementById:id=>byId[id]??(byId[id]={addEventListener(){}})};
        global.window={addEventListener(){}};
        global.location={pathname:route};
        const crypto={getRandomValues(a){a.fill(9);return a}};
        let requestPaths=[], requestPending;
        global.fetch=(p, opts)=>{requestPaths.push(p);return new Promise(resolve=>{requestPending=resolve})};
    """ + script + """
        (async()=>{
          const good={generated_at:new Date().toISOString(),status:'BUY UP NOW',market:{
            ticker:'KXBTC15M-TEST',quote_received_at:new Date().toISOString(),
            signal_expires_at:new Date(Date.now()+4000).toISOString(),quote:{ub:.42,ua:.43}}};
          let a=load(); await load();
          requestPending({ok:true,json:async()=>good}); await a;
          const live=byId.action.textContent, quote=byId.upq.textContent;
          a=load(); requestPending({ok:false,status:503}); await a;
          const failure=byId.action.textContent, afterFailure=byId.upq.textContent;
          a=load(); requestPending({ok:true,json:async()=>({...good,market:{
            ...good.market,quote_received_at:new Date(Date.now()-11000).toISOString()}})}); await a;
          const afterStale=byId.upq.textContent;
          a=load(); requestPending({ok:true,json:async()=>({...good,market:{
            ...good.market,signal_expires_at:new Date(Date.now()-1000).toISOString()}})}); await a;
          const expired=[byId.action.textContent,byId.why.textContent];
          renderStatus({...good,live_signals:{enabled:true,ticker:'KXBTC15M-TEST',final5:'WAIT',
            positions:{UP:{state:'ENTRY WINDOW',signal_ask:.425,expires_at:(Date.now()+4000)/1000}}}});
          const command=byId.livesignals.textContent;
          renderStatus({fetch_error:'unreachable'});
          const liveOutage=byId.livesignals.textContent;
          console.log(JSON.stringify({live,quote,failure,afterFailure,afterStale,expired,command,liveOutage,requestPaths,id:confirmationId()}));
        })().catch(e=>{console.error(e);process.exitCode=1});
    """)
    assert result["requestPaths"] == [expected] * 4
    assert (result["live"], result["quote"]) == ("BUY UP NOW", "42¢ / 43¢")
    assert (result["failure"], result["afterFailure"], result["afterStale"]) == ("SYSTEM INACTIVE", "— / —", "— / —")
    assert result["expired"] == ["WAIT", "Paper signal expired. Waiting for a new signal."]
    assert result["command"].startswith("BUY UP ")
    assert result["liveOutage"] == "Live signal feed unavailable"
    assert result["id"] == "09090909-0909-4909-8909-090909090909"


def test_horizon_widget_uses_quote_expiry_and_market_close():
    html = (ROOT / "scripts/smart_scalp_page.html").read_text()
    source = html[html.index("const horizons="):html.index("function tick()")]
    result = node("""
        let clock=102;
        const nodes={}; const $=id=>nodes[id]??(nodes[id]={});
        const now=()=>clock*1000, c=x=>x==null?'—':Math.round(x*100)+'¢', hms=x=>String(x/1000);
    """ + source + """
        horizonView={quote_received_at:100,quote_expires_at:105,closes_at:345,prediction_at:100,
          ticker:'CURRENT',primary_call:'WAIT',reason:'unvalidated',
          contracts:{UP:{bid:.42,ask:.43,forecasts:{120:{bid_direction:'RISE',prediction_expires_at:103}}},
            DOWN:{bid:.57,ask:.58,forecasts:{120:{bid_direction:'FALL',prediction_expires_at:103}}}}};
        renderHorizons();
        const fresh=[nodes['horizon-meta'].textContent,nodes['horizon-rows'].innerHTML];
        clock=103;
        renderHorizons();
        const expired=nodes['horizon-rows'].innerHTML;
        clock=105;
        renderHorizons();
        const stale=[nodes['horizon-meta'].textContent,nodes['horizon-rows'].innerHTML];
        console.log(JSON.stringify({fresh,expired,stale}));
    """)
    assert "UP 42¢ bid / 43¢ ask" in result["fresh"][0]
    assert all(label in result["fresh"][1] for label in ("RISE", "FALL", "Expires 103 UTC"))
    assert "RISE" not in result["expired"] and "FALL" not in result["expired"]
    assert result["stale"][0] == "—" and "RISE" not in result["stale"][1]


def test_repeated_server_timestamp_cannot_hold_forecast_open():
    html = (ROOT / "scripts/smart_scalp_page.html").read_text()
    source = html.split("<script>", 1)[1].split("</script>", 1)[0]
    source = source.replace("load();setInterval(load,2000);setInterval(tick,250);", "")
    result = node("""
      let clock=100000;
      Date.now=()=>clock;
      const nodes={};
      global.document={body:{classList:{toggle(){}}},getElementById:id=>nodes[id]??(nodes[id]={addEventListener(){}})};
      global.window={addEventListener(){}};
      global.location={pathname:'/scalp'};
      const snapshot={served_at:new Date(100000).toISOString(),generated_at:new Date(100000).toISOString(),status:'WAIT',
        scalp_horizons:{quote_received_at:100,quote_expires_at:105,closes_at:500,prediction_at:100,
          ticker:'CURRENT',primary_call:'WAIT',reason:'unvalidated',contracts:{
            UP:{bid:.42,ask:.43,forecasts:{120:{bid_direction:'RISE',prediction_expires_at:103}}},DOWN:{}}}};
      global.fetch=async()=>({ok:true,json:async()=>snapshot});
    """ + source + """
      (async()=>{
        await load();
        const before=nodes['horizon-rows'].innerHTML;
        clock=103500;
        await load();
        const after=nodes['horizon-rows'].innerHTML;
        console.log(JSON.stringify({before,after}));
      })().catch(e=>{console.error(e);process.exitCode=1});
    """)
    assert "RISE" in result["before"] and "RISE" not in result["after"]
