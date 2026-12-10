"""Hourly SLEDGEHAMMER checkpoint (server-side, read-only, append-only JSONL; runs from cron at nice 19).

Records: service state + restart counters, CPU/RSS of the main services, disk, 8770 status (build, errors, quote
age, scanners, target scalper incl. withheld reasons), Telegram deliveries in the last hour by kind and status
(8770 outbox + 8768 alert service), FIRST 6 MIN / FINAL 5 MIN deliveries, independent scalp results (target-scalper
ledger: trades, target hits, net after fees), master-recorder rows. Never sends anything; never writes to service DBs.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import time
import urllib.request
from pathlib import Path

HOME = Path.home() / "dual-ai-alerts"
OUT = HOME / "ops" / "checkpoints.jsonl"
UNITS = ("kalshi-smart-scalp", "kalshi-scalp-telegram", "kalshi-scalp-account", "kalshi-dual-ai-alerts",
         "kalshi-orderbook", "kalshi-xvenue", "kalshi-derivatives", "kalshi-crossmarket")


def sh(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def main():
    now = time.time()
    cp = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "services": {}}
    for u in UNITS:
        pid = sh("systemctl", "show", "-p", "MainPID", "--value", u)
        st = {"active": sh("systemctl", "is-active", u), "restarts": sh("systemctl", "show", "-p", "NRestarts", "--value", u)}
        if pid and pid != "0":
            ps = sh("ps", "-o", "%cpu=,rss=", "-p", pid)
            if ps:
                c, r = ps.split()[:2]
                st.update(cpu_pct=float(c), rss_mb=round(int(r) / 1024))
        cp["services"][u] = st
    du = shutil.disk_usage("/")
    cp["disk_free_gb"] = round(du.free / 1e9, 1)
    cp["load"] = os.getloadavg()
    try:
        s = json.load(urllib.request.urlopen("http://127.0.0.1:8770/scalp/api/status", timeout=5))
        h = s.get("scalp_horizons") or {}
        cp["scalp"] = {"build": (s.get("build_commit") or "")[:7], "errors": s.get("errors"),
                       "quote_age_s": (h.get("quote") or {}).get("quote_age") if isinstance(h, dict) else None,
                       "target_scalper": {k: (s.get("target_scalper") or {}).get(k) for k in
                                          ("status", "signals", "closed", "scored", "wins", "target_hits", "net_total", "withheld")},
                       "scanners": {k: {x: (s.get(k) or {}).get(x) for x in ("status", "signals", "scored", "wins", "net_total")}
                                    for k in ("opportunity_scanner", "opportunity_scanner_chart2")},
                       "master_rows_since_start": (s.get("master_shadow") or {}).get("rows_written_since_start")}
    except Exception as exc:  # noqa: BLE001
        cp["scalp"] = {"error": type(exc).__name__}
    try:
        d = ro(HOME / "scalp" / "notify.sqlite3")
        cp["telegram_8770_last_hour"] = [list(r) for r in d.execute(
            "SELECT kind, status, COUNT(*), ROUND(AVG(latency_s),2) FROM notices WHERE created_at > ? GROUP BY 1,2",
            (now - 3600,))]
    except Exception as exc:  # noqa: BLE001
        cp["telegram_8770_last_hour"] = {"error": type(exc).__name__}
    try:
        a = ro(HOME / "sent.sqlite3")
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - 3600))
        cp["telegram_8768_last_hour"] = [list(r) for r in a.execute(
            "SELECT status, COUNT(*) FROM deliveries WHERE at > ? GROUP BY 1", (since,))]
        cp["minute6_last_hour"] = [list(r) for r in a.execute(
            "SELECT status, COUNT(*) FROM minute6_deliveries WHERE at > ? GROUP BY 1", (since,))]
    except Exception as exc:  # noqa: BLE001
        cp["telegram_8768_last_hour"] = {"error": type(exc).__name__}
    try:
        led = ro(HOME / "scalp" / "scalp.sqlite3")
        rows = led.execute("SELECT net, detail FROM events WHERE book='TARGET_SCALP_SHADOW' AND kind='SHADOW_TGT_EXIT'").fetchall()
        nets = [n for n, _ in rows if n is not None]
        hits = sum(1 for _, d in rows if json.loads(d or "{}").get("reason") == "TARGET REACHED")
        cp["independent_scalps_all_time"] = {"trades": len(rows), "scored": len(nets), "target_hits": hits,
                                             "profitable": sum(1 for v in nets if v > 0),
                                             "net_total": round(sum(nets), 2), "net_per_trade": round(sum(nets) / len(nets), 4) if nets else None}
    except Exception as exc:  # noqa: BLE001
        cp["independent_scalps_all_time"] = {"error": type(exc).__name__}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(cp, separators=(",", ":")) + "\n")
    print(json.dumps(cp)[:600])


if __name__ == "__main__":
    main()
